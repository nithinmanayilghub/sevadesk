"use client";
// ChatPanel (story 4.1, FR-15): the Customer's own chat on the Chat Page.
// - loads this browser's Messages (the visitor cookie picks the chat; we never send an id)
// - bubbles: the Customer on the right, the Business on the left (UX-DR7); a team reply shows
//   the Business name above it, the Agent "SevaDesk assistant" (story 4.4)
// - a live region, so screen readers announce new Messages (UX-DR32)
// - the DPDP notice above the composer until the first Message (NFR-8)
// - a failed send shows "Not sent · Retry" and keeps the text while the page is open (UX-DR13)
//
// - stays live (story 4.2, AD-7): polls every 5 s with the cursor, and adds new Messages.
//   It polls only once the chat exists (a cursor, or one saved send). "Reconnecting…" after
//   3 failed polls in a row.
//
// The bubbles, the composer, and the live thread are shared with the Inbox:
// ChatBubble.tsx, Composer.tsx, lib/useLiveThread.ts.
//
// Keep this light (NFR-6, 200 KB first load): plain elements, no ui/button, no icon sets.
import { useEffect } from "react";
import { api } from "@/api/client";
import { chatBookingState, useExpiryFlip } from "@/lib/bookingState";
import { useLiveThread } from "@/lib/useLiveThread";
import { authorLabel, Bubble, SentBubble } from "./ChatBubble";
import { Composer } from "./Composer";
import { PILL_BUTTON } from "./pillButton";
import { type ChatAction, QuickReplies } from "./QuickReplies";
import { TypingIndicator } from "./TypingIndicator";

const COMPOSER_ID = "chat-message";

// The banner after a Slot tap (Story 6.6, UX-DR8). The time is in the chat already (the tapped chip).
export const REQUEST_SENT_TEXT = (businessName: string) =>
  `Request sent ✓ ${businessName} will confirm soon. You'll see the update here.`;

// Nobody confirmed within 12 h (Story 6.9, FR-18a, UX-DR21). Exact copy from the Voice table.
// "Below" is the composer: the Customer may ask again in the same chat.
export const EXPIRED_TEXT = "Not confirmed. Please contact the business, or send a new request below.";

export function ChatPanel({
  slug,
  businessName,
  takingRequests,
  demo,
  onHasMessages,
}: {
  slug: string;
  businessName: string;
  takingRequests: boolean;
  // The public demo (story 6.3): a test site, so the notice asks for no real details.
  demo: boolean;
  onHasMessages: (has: boolean) => void;
}) {
  // Load, poll every 5 s, merge, and sends: all in useLiveThread (shared with the Inbox). It
  // polls only once the chat exists (a cursor, or one saved send). A slug that is gone (404)
  // shows nothing here: the page already says "Chat page not found".
  const thread = useLiveThread({
    fetch: (cursor, signal) =>
      signal
        ? api.GET("/api/v1/chat/{chat_slug}/messages", {
            params: { path: { chat_slug: slug }, query: { cursor } },
            signal,
          })
        : api.GET("/api/v1/chat/{chat_slug}/messages", {
            params: { path: { chat_slug: slug } },
          }),
    post: (body, clientMessageId, chip) =>
      api.POST("/api/v1/chat/{chat_slug}/messages", {
        params: { path: { chat_slug: slug } },
        // A chip tap also says WHICH chip (story 6.5); typed text sends no chip at all.
        body: { body, client_message_id: clientMessageId, ...(chip && { chip }) },
      }),
    inputs: [slug],
    fastWhilePending: true, // poll every 1.5 s while the Agent writes (story 6.1)
  });

  // One list, sorted by seq: a reply polled after the Customer's send shows below it.
  const { items } = thread;

  // The chat's Booking, with "expired" worked out here at expires_at (Story 6.9): a "no change"
  // poll never says so. useExpiryFlip draws the page again at that moment.
  const snapshot = thread.data?.snapshot;
  const expiresAt = snapshot?.booking_expires_at ?? null;
  const now = useExpiryFlip(expiresAt);
  const booking = chatBookingState(snapshot?.booking_state ?? null, expiresAt, now);
  const hasMessages = items.length > 0;

  // Chips (stories 6.4, 6.5, UX-DR9): only under the LAST item, and only while the Agent has
  // the chat. Once the Customer writes again, or a person takes over, the choices no longer apply.
  const last = items.at(-1);
  const chipMessage =
    last?.kind === "saved" &&
    last.message.author_type === "agent" &&
    thread.data?.snapshot?.conversation_state === "agent"
      ? last.message
      : null;
  const chips = chipMessage?.actions ?? [];

  // A tap sends the chip's label as the Message, plus WHICH chip it was (the Agent Message's seq
  // and the chip's index). The server copies the real chip from its own saved reply (AR-13). Then
  // put focus in the box (the buttons go away, so focus must not get lost).
  function pick(chip: ChatAction, index: number) {
    if (chipMessage) thread.send(chip.label, { seq: chipMessage.seq, index });
    document.getElementById(COMPOSER_ID)?.focus();
  }

  // Tell the page (it folds the Services list on mobile). In an effect: never during render.
  useEffect(() => onHasMessages(hasMessages), [hasMessages, onHasMessages]);

  if (thread.status === "not_found") return null; // the page already says "Chat page not found"

  return (
    <section aria-label="Chat" className="flex flex-col gap-3">
      {/* Always in the page, empty while all is well: a live region added together with its
          text is often not announced. */}
      <p role="status" aria-label="Connection" className="text-sm text-muted-foreground">
        {thread.reconnecting ? "Reconnecting…" : ""}
      </p>
      {/* Always in the page, even empty (the same reason). role="log" = new lines are added at the end. */}
      <ol role="log" aria-live="polite" className="flex flex-col gap-2">
        {items.map((entry) =>
          entry.kind === "saved" ? (
            <Bubble
              key={`seq-${entry.message.seq}`}
              authorType={entry.message.author_type}
              lang={entry.message.lang}
              body={entry.message.body}
              label={authorLabel(entry.message.author_type, businessName)}
            />
          ) : (
            <SentBubble
              key={entry.item.clientMessageId}
              item={entry.item}
              authorType="customer"
              onRetry={thread.retry}
            />
          ),
        )}
      </ol>
      {/* The Agent is writing: dots after 1 s, "Still working…" after 10 s (story 6.1, UX-DR22). */}
      <TypingIndicator pending={thread.replyPending} />
      {/* "Request sent ✓" (Story 6.6) while a Booking Request is open; the expired copy (Story
          6.9) once nobody confirmed it in time. Outside the log and above the chips. Always in
          the page, empty otherwise (a live region added together with its text is often not
          announced). */}
      <p role="status" aria-label="Booking request" className="text-sm font-medium">
        {booking === "requested" ? REQUEST_SENT_TEXT(businessName) : booking === "expired" ? EXPIRED_TEXT : ""}
      </p>

      {thread.status === "loading" && (
        <div
          aria-busy="true"
          aria-label="Loading chat"
          className="h-24 animate-pulse rounded-xl bg-muted"
        />
      )}

      {thread.status === "failed" && (
        <div className="flex flex-col items-start gap-3">
          <p role="alert">Could not load the chat.</p>
          <button type="button" className={PILL_BUTTON} onClick={thread.reload}>
            Try again
          </button>
        </div>
      )}

      {/* The composer only once the chat has loaded: that GET set the visitor cookie, so the
          first send cannot make a second cookie. */}
      {thread.status === "ready" && takingRequests && (
        <>
          {/* The DPDP notice (India's data protection law), before the first Message (NFR-8). */}
          {!hasMessages && (
            <>
              <p className="text-sm text-muted-foreground">
                We collect your name, phone, and address only to book your job.{" "}
                {businessName} can delete them on request.
              </p>
              {/* The public demo (story 6.3): a public test site; OpenAI gets the raw text, and Langfuse keeps free-text addresses unmasked. */}
              {demo && (
                <p className="text-sm text-muted-foreground">
                  This is a demo. Please do not type real personal details.
                </p>
              )}
            </>
          )}
          {chips.length > 0 && <QuickReplies chips={chips} onPick={pick} />}
          <Composer
            id={COMPOSER_ID}
            label="Message"
            placeholder="Type a message…"
            onSend={thread.send}
          />
        </>
      )}
    </section>
  );
}
