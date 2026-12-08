"use client";
// QuickReplies (stories 6.4, 6.5, UX-DR8, UX-DR9): the chips under the Agent's last reply. Real
// buttons, so a keyboard and a screen reader can use them. Typing still works too.
// ChatPanel draws this OUTSIDE the role="log" list, so a screen reader does not read the
// buttons again as part of the chat (and they go away without a "removed" announcement).
// Keep this light (NFR-6): plain elements, no ui/button.
//
// Four kinds of chip (the server picks them; "type" says which): a Service, the Price ("Accept
// ₹499"), a free time ("Tomorrow 10:00 am", Story 6.6), and a plain action ("No", "Other times",
// "Talk to the team"). A tap passes the chip's index: the server needs only WHICH chip was
// tapped, never its quote id or time (AR-13).
import type { components } from "@/api/schema";
import { PILL_BUTTON } from "./pillButton";

export type ChatAction = components["schemas"]["MessageOut"]["actions"][number];

// UX-DR8: the words under a Price chip.
export const PRICE_NOTE = "Final price after inspection. Parts extra.";

export function QuickReplies({
  chips,
  onPick,
}: {
  chips: ChatAction[];
  onPick: (chip: ChatAction, index: number) => void;
}) {
  const hasPrice = chips.some((chip) => chip.type === "price");
  return (
    <div className="space-y-1">
      <div role="group" aria-label="Quick replies" className="flex flex-wrap gap-2">
        {/* Keyed by place: the row never changes order while it is on screen. */}
        {chips.map((chip, index) => (
          <button key={index} type="button" className={PILL_BUTTON} onClick={() => onPick(chip, index)}>
            {chip.label}
          </button>
        ))}
      </div>
      {hasPrice && <p className="text-sm text-muted-foreground">{PRICE_NOTE}</p>}
    </div>
  );
}
