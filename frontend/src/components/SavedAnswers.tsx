"use client";
// The list of Saved Answers on the Ask page (Story 10.2): the newest 100 of this Business.
// The server writes both texts of a line and sorts the lines; this file only shows them. A tap opens one.
// An empty list shows nothing: AskView shows the example questions then.
import type { components } from "@/api/schema";
import { LoadFailed } from "@/components/LoadFailed";
import { formatMoment } from "@/lib/time";
import type { Loaded } from "@/lib/useLoad";

type Saved = components["schemas"]["SavedAnswersOut"];

export function SavedAnswers({ saved, onOpen }: { saved: Loaded<Saved>; onOpen: (id: string) => void }) {
  if (saved.status === "loading") {
    // Skeleton rows while we wait (UX-DR25).
    return (
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-2">
        {[0, 1, 2].map((n) => (
          <div key={n} className="h-16 animate-pulse rounded-lg bg-muted" />
        ))}
      </div>
    );
  }
  if (saved.status !== "ready") return <LoadFailed onRetry={saved.reload} />;

  const { answers, timezone } = saved.data;
  if (answers.length === 0) return null;
  const now = new Date();
  return (
    <section className="flex flex-col gap-3">
      <h2 className="text-lg font-semibold">Saved answers</h2>
      <ul className="flex min-w-0 flex-col divide-y">
        {answers.map((line) => (
          <li key={line.saved_answer_id} className="min-w-0">
            <button
              type="button"
              className="flex min-h-11 w-full min-w-0 flex-col gap-1 rounded-lg px-2 py-3 text-left hover:bg-muted"
              onClick={() => onOpen(line.saved_answer_id)}
            >
              <span lang={line.language} className="flex min-w-0 flex-col gap-1">
                <span className="text-sm font-medium break-words">{line.about}</span>
                <span className="text-sm break-words">{line.result}</span>
              </span>
              <time dateTime={line.asked_at} className="text-xs text-muted-foreground">
                {formatMoment(line.asked_at, now, timezone)}
              </time>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
