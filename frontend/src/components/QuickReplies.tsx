"use client";
// QuickReplies (story 6.4, UX-DR9): the chips under the Agent's last reply. Real buttons, so a
// keyboard and a screen reader can use them. Typing still works too: a chip only saves typing.
// ChatPanel draws this OUTSIDE the role="log" list, so a screen reader does not read the
// buttons again as part of the chat (and they go away without a "removed" announcement).
// Keep this light (NFR-6): plain elements, no ui/button.
import type { components } from "@/api/schema";
import { PILL_BUTTON } from "./pillButton";

export type ChatAction = components["schemas"]["ServiceChip"];

export function QuickReplies({
  chips,
  onPick,
}: {
  chips: ChatAction[];
  onPick: (chip: ChatAction) => void;
}) {
  return (
    <div role="group" aria-label="Quick replies" className="flex flex-wrap gap-2">
      {chips.map((chip) => (
        <button key={chip.service_id} type="button" className={PILL_BUTTON} onClick={() => onPick(chip)}>
          {chip.label}
        </button>
      ))}
    </div>
  );
}
