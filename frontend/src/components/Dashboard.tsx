"use client";
// The Dashboard (story 8.1, FR-28): today at a glance for Owner and Staff, in one snapshot from
// GET /api/v1/dashboard. The server builds every list and every rule; this file only shows them.
// - First load: skeleton rows; a failure shows "Try again" (UX-DR25).
// - Live: the shared 5 s poll (usePoll, AD-7) swaps in each new snapshot. "Reconnecting…" after
//   3 failed polls. A poll that started before a tap never shows its older answer (reserve).
// - Waiting Booking Requests use the SAME card as the chat (UX-DR10). After Confirm, Change or
//   Decline the page says why (if anything went wrong) and loads again.
// - Tap a job: the Booking detail sheet, as on the Calendar. Tap a chat: its Conversation.
// - No revenue anywhere (FR-28): there are no invoices before P2.
// The /app layout already shows "No access" to a User without see_dashboard.
import Link from "next/link";
import { useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { usePoll } from "@/api/usePoll";
import { formatClockRange, formatListTime } from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { type BookingChange, BookingDetailSheet } from "./BookingDetailSheet";
import { BookingRequestDetails } from "./BookingRequestCard";
import { BookingStatus } from "./BookingStatus";
import { LoadFailed } from "./LoadFailed";
import { BookingRequestBadge, StatusBadge } from "./StatusBadge";

const PATH = "/api/v1/dashboard";

type Snapshot = components["schemas"]["DashboardOut"];
type Card = Snapshot["waiting_requests"][number];

export function Dashboard() {
  const dashboard = useLoad(() => api.GET(PATH), []);
  // One message for the whole page: a card can vanish on reload, but its "why" must stay.
  const [message, setMessage] = useState("");
  // The open job, by id only: the sheet reads the NEWEST copy from the data (like CalendarView).
  const [selectedId, setSelectedId] = useState<string | null>(null);

  // replace() here is fine: a timer callback, not a child's effect (see useLoad).
  const { reconnecting } = usePoll(
    async (signal) => {
      // Take a ticket NOW: if a tap reloads while this poll runs, its answer is older and dropped.
      const replaceIfNewest = dashboard.reserve();
      const { data } = await api.GET(PATH, { signal });
      // Stopped meanwhile (the screen closed): drop this older answer.
      if (signal.aborted) return false;
      if (data === undefined) return false; // 429 and 5xx count as failures
      replaceIfNewest(data);
      return true;
    },
    { enabled: dashboard.status === "ready" },
  );

  // After a card's POST: say why (empty when it worked), and load the new snapshot.
  function settled(why: string) {
    setMessage(why);
    dashboard.reload();
  }

  // After Cancel or Complete the job is no longer "confirmed today": close the sheet and reload.
  // A "reload" (someone acted first) keeps the sheet open on the newest copy, with its message.
  function changed(change: BookingChange) {
    if (change !== "reload") setSelectedId(null);
    dashboard.reload();
  }

  if (dashboard.status === "failed" || dashboard.status === "not_found") {
    return <LoadFailed onRetry={dashboard.reload} />;
  }
  if (dashboard.status === "loading") {
    return (
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-2">
        {[0, 1, 2].map((n) => (
          <div key={n} className="h-16 animate-pulse rounded-lg bg-muted" />
        ))}
      </div>
    );
  }

  const data = dashboard.data;
  const selected = data.jobs_today.find((job) => job.booking_id === selectedId) ?? null;
  const nothing = data.jobs_today.length === 0 && data.waiting_requests.length === 0 && data.handoffs.length === 0;
  return (
    <div className="flex min-w-0 flex-col gap-6">
      <p aria-live="polite" className="text-sm text-muted-foreground empty:hidden">
        {reconnecting ? "Reconnecting…" : ""}
      </p>
      <Summary data={data} />
      {message && (
        <p role="alert" className="text-sm text-destructive">
          {message}
        </p>
      )}
      {nothing && <p className="text-muted-foreground">Nothing needs you right now.</p>}

      {(data.waiting_requests.length > 0 || data.handoffs.length > 0) && (
        <section aria-labelledby="needs-action" className="flex flex-col gap-3">
          <h2 id="needs-action" className="text-lg font-semibold">
            Needs action
          </h2>
          {data.waiting_requests.map((card) => (
            // key: a reordered list must never hand one card's open sheet to another card.
            <div key={card.booking_id} className="flex flex-col gap-1">
              <BookingRequestDetails card={card} onSettled={settled} />
              <OpenChat card={card} />
            </div>
          ))}
          <HandoffRows data={data} />
        </section>
      )}

      {data.jobs_today.length > 0 && (
        <section aria-labelledby="today" className="flex flex-col gap-3">
          <h2 id="today" className="text-lg font-semibold">
            Today
          </h2>
          <ul className="flex flex-col divide-y rounded-lg border">
            {data.jobs_today.map((job) => (
              <li key={job.booking_id}>
                <button
                  type="button"
                  onClick={() => setSelectedId(job.booking_id)}
                  className="flex min-h-11 w-full min-w-0 flex-col items-start gap-0.5 px-3 py-2 text-left hover:bg-muted"
                >
                  <span className="text-sm text-muted-foreground">
                    {formatClockRange(job.starts_at, job.ends_at, data.timezone)}
                  </span>
                  <span className="font-medium">{job.service_name}</span>
                  <span className="truncate text-sm">{job.customer_name ?? job.customer_phone ?? "Customer"}</span>
                  {/* Every job here is confirmed, so only a job that moved needs a pill (Story 9.3). */}
                  {job.progress !== "not_started" && <BookingStatus state={job.state} progress={job.progress} />}
                </button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <BookingDetailSheet
        booking={selected}
        timeZone={data.timezone}
        onClose={() => setSelectedId(null)}
        onChanged={changed}
      />
    </div>
  );
}

// The four numbers at the top (the mock): each opens the screen with the details behind it.
function Summary({ data }: { data: Snapshot }) {
  const tile = "flex min-h-11 items-center rounded-lg border bg-card px-3 py-2 text-sm font-medium";
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      <Link href="/app/calendar" className={`${tile} hover:bg-muted`}>
        {`${data.jobs_today.length} Jobs today`}
      </Link>
      {/* The waiting requests are on this page: jump down to them. None waiting: nothing to open. */}
      {data.waiting_requests.length > 0 ? (
        <a href="#needs-action" className={`${tile} hover:bg-muted`}>
          {`${data.waiting_requests.length} Waiting`}
        </a>
      ) : (
        <span className={tile}>0 Waiting</span>
      )}
      <Link href="/app/inbox" className={`${tile} hover:bg-muted`}>
        {`${data.new_chats_this_week} Chats this week`}
      </Link>
      <Link href="/app/calendar" className={`${tile} hover:bg-muted`}>
        {`${data.confirmed_bookings_this_week} Bookings this week`}
      </Link>
    </div>
  );
}

// A request's detail screen is its chat. A request always comes from a chat; no chat, no link.
function OpenChat({ card }: { card: Card }) {
  if (card.conversation_id === null) return null;
  const who = card.customer_name ?? card.customer_phone ?? "New visitor";
  return (
    <Link
      href={`/app/inbox/${card.conversation_id}`}
      aria-label={`Open chat with ${who}`}
      className="flex min-h-11 items-center self-start text-sm text-brand underline-offset-4 hover:underline"
    >
      Open chat
    </Link>
  );
}

// The chats that need a person (Handoff), as Inbox rows: each opens its Conversation.
function HandoffRows({ data }: { data: Snapshot }) {
  if (data.handoffs.length === 0) return null;
  const now = new Date();
  return (
    <ul className="flex min-w-0 flex-col divide-y rounded-lg border">
      {data.handoffs.map((row) => (
        <li key={row.conversation_id} className="min-w-0">
          <Link
            href={`/app/inbox/${row.conversation_id}`}
            className="flex min-h-11 min-w-0 flex-col gap-1 px-3 py-2 hover:bg-muted"
          >
            <span className="flex items-center justify-between gap-2">
              <span className="flex items-center gap-2">
                <StatusBadge state={row.state} />
                {row.booking_badge === "requested" && <BookingRequestBadge />}
              </span>
              <time dateTime={row.last_message_at} className="shrink-0 text-xs text-muted-foreground">
                {formatListTime(row.last_message_at, now, data.timezone)}
              </time>
            </span>
            <span className="truncate text-sm text-muted-foreground">{row.last_message_preview}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
