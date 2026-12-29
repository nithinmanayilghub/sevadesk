"use client";
// JobSteps (Story 9.2, FR-33): the "On the way", "Started" and "Done" buttons of one job.
// - The SERVER decides which steps are possible (job.steps, bookings/status.py). No rules here.
// - Each step has its own fixed column. When "On the way" goes away, its place stays empty: if
//   "Started" moved there, a double tap would save it too, and no step can be undone.
// - "Done" asks first. The other two save at once.
// - A tap that gets no answer in 10 s counts as failed. Trying again is safe: the server keeps
//   the first saved time.
// The page (JobsView) shows every message, because this card may go away.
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

type Job = components["schemas"]["JobOut"];
type JobStep = Job["steps"][number];
type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];
export type JobStepOut = components["schemas"]["JobStepOut"];

const STEP_BUTTONS: { step: JobStep; label: string; column: string }[] = [
  { step: "on_the_way", label: "On the way", column: "col-start-1" },
  { step: "started", label: "Started", column: "col-start-2" },
  { step: "done", label: "Done", column: "col-start-3" },
];
const FAILED = "Could not update the job. Try again.";
const SAVE_TIMEOUT_MS = 10_000;

export function JobSteps({
  job,
  onStart,
  onSaved,
  onProblem,
}: {
  job: Job;
  onStart: () => void; // a request starts: the page clears its old message
  onSaved: (saved: JobStepOut) => void;
  onProblem: (message: string, reload: boolean) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  // A ref, not only state: two quick taps can both run before React shows "busy".
  const saving = useRef(false);
  const doneButton = useRef<HTMLButtonElement>(null);

  async function save(step: JobStep) {
    if (saving.current) return;
    saving.current = true;
    setBusy(true);
    setConfirming(false);
    onStart();
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), SAVE_TIMEOUT_MS);
    try {
      const { data, error, response } = await api.POST("/api/v1/jobs/{booking_id}/steps", {
        params: { path: { booking_id: job.booking_id } },
        body: { step },
        signal: request.signal,
      });
      if (data) onSaved(data);
      else if (response.status === 409 || response.status === 404) {
        // The job changed since the page loaded: say why, and get the real list.
        onProblem((error as ErrorEnvelope | undefined)?.error.message ?? FAILED, true);
      } else if (response.status !== 401) onProblem(FAILED, false); // 401: on the way to /login
    } catch {
      onProblem(FAILED, false); // network down, or too slow
    } finally {
      clearTimeout(timer);
      saving.current = false;
      setBusy(false);
    }
  }

  if (job.steps.length === 0) return null;
  const who = job.customer_name ?? "customer"; // a screen reader hears whom each button is for
  return (
    <>
      <div className="grid grid-cols-3 gap-2">
        {STEP_BUTTONS.filter(({ step }) => job.steps.includes(step)).map(({ step, label, column }) => (
          // aria-disabled, not disabled: a disabled button loses keyboard focus. save() ignores taps.
          <Button
            key={step}
            ref={step === "done" ? doneButton : undefined}
            variant="outline"
            className={`min-h-11 px-2 ${column}`}
            aria-label={`${label} for ${who}`}
            aria-disabled={busy || undefined}
            onClick={() => {
              if (step !== "done") void save(step);
              else if (!saving.current) setConfirming(true);
            }}
          >
            {label}
          </Button>
        ))}
      </div>
      <AlertDialog open={confirming} onOpenChange={setConfirming}>
        {/* The dialog has no Trigger of its own, so it does not know where the focus came from. */}
        <AlertDialogContent onCloseAutoFocus={() => doneButton.current?.focus()}>
          <AlertDialogHeader>
            <AlertDialogTitle>Mark this job as done?</AlertDialogTitle>
            <AlertDialogDescription>This cannot be undone.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel className="min-h-11">No</AlertDialogCancel>
            <Button className="min-h-11" onClick={() => void save("done")}>
              Yes
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
