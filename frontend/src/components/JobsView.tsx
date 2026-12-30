"use client";
// JobsView (Story 9.1, FR-32): the jobs assigned to the person who is logged in, on one phone page.
// - The backend picks the jobs (own, confirmed, up to 7 days ahead). This file only draws them.
// - A missing detail says "Not given", and its button (Call, Open map) is not shown.
// - The page loads again when the person comes back to it, so a cancelled job goes away.
//   A Technician is often on a weak signal: if that reload fails, the jobs STAY on screen (the
//   address is still needed), and a line says that the list may be old, with a Try again button.
//   refresh() is here and not in useLoad, because useLoad's reload() removes the old data when it
//   fails. Only this page must keep it.
// - The steps (Story 9.2, FR-33): JobSteps sends the tap; this page puts the answer in the list.
//   A refused tap (e.g. the job was cancelled) shows its message HERE, not in the card, because
//   the reload may take the card away.
// Every time is on the Business clock (UX-DR4).
import { MapPin, Phone } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { mapLink } from "@/lib/mapLink";
import { formatRupees } from "@/lib/money";
import { formatClockRange, formatDate, localDate } from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { type JobProgress, PROGRESS_BADGES } from "./BookingStatus";
import { type JobStepOut, JobSteps } from "./JobSteps";
import { LoadFailed } from "./LoadFailed";

type Jobs = components["schemas"]["JobsOut"];
type Job = Jobs["jobs"][number];

// A reload that takes longer counts as failed. Without a limit, a hung request would leave an old
// list on screen with no warning.
const REFRESH_TIMEOUT_MS = 10_000;

const PROGRESS_LABEL: Record<JobProgress, string> = {
  not_started: "Not started",
  on_the_way: PROGRESS_BADGES.on_the_way.label,
  started: PROGRESS_BADGES.started.label,
};
const headingId = (bookingId: string) => `job-${bookingId}`;

export function JobsView() {
  const jobs = useLoad<Jobs>(() => api.GET("/api/v1/jobs"), []);
  const { status, reload, replace, reserve } = jobs;
  const [mayBeOld, setMayBeOld] = useState(false);
  // The number of the newest refresh. Only that one may change the screen.
  const newest = useRef(0);
  const refreshing = useRef(false);
  const [problem, setProblem] = useState(""); // why the last tap was refused
  const [announcement, setAnnouncement] = useState(""); // the last saved step, for a screen reader
  const pageHeading = useRef<HTMLHeadingElement>(null);
  const tapped = useRef<string | null>(null); // the job whose tap was just answered

  const refresh = useCallback(async () => {
    if (status !== "ready") {
      reload(); // no jobs on screen to keep: the normal load, with its own states
      return;
    }
    const run = ++newest.current;
    refreshing.current = true;
    const put = reserve(); // does nothing if a normal load started meanwhile
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), REFRESH_TIMEOUT_MS);
    const answer = await api
      .GET("/api/v1/jobs", { signal: request.signal })
      .catch(() => null) // network down, or too slow
      .finally(() => clearTimeout(timer));
    if (run !== newest.current) return; // a newer refresh started: it decides
    refreshing.current = false;
    if (answer?.response.status === 401) return; // the browser is on its way to /login
    if (answer?.data) put(answer.data);
    setMayBeOld(!answer?.data);
  }, [status, reload, reserve]);

  useEffect(() => {
    function onVisibilityChange() {
      if (document.visibilityState === "visible") void refresh();
    }
    document.addEventListener("visibilitychange", onVisibilityChange);
    return () => document.removeEventListener("visibilitychange", onVisibilityChange);
  }, [refresh]);

  // A saved step takes its button away, and Done or a cancel takes the whole card away. If the
  // focus was there, put it on the card's heading, or on the page's heading. Else a keyboard or
  // screen reader user starts again from the top of the page.
  const list = jobs.status === "ready" ? jobs.data : null;
  useEffect(() => {
    if (tapped.current === null) return;
    if (document.activeElement === document.body) {
      const heading = document.getElementById(headingId(tapped.current)) ?? pageHeading.current;
      heading?.focus({ preventScroll: true });
    }
    tapped.current = null;
  }, [list]);

  function onStart() {
    setProblem("");
    setAnnouncement("");
  }

  function onSaved(job: Job, saved: JobStepOut) {
    tapped.current = job.booking_id;
    replace((current) => ({
      ...current,
      jobs:
        saved.state === "completed"
          ? current.jobs.filter((one) => one.booking_id !== saved.booking_id)
          : current.jobs.map((one) =>
              one.booking_id === saved.booking_id ? { ...one, progress: saved.progress, steps: saved.steps } : one,
            ),
    }));
    const step = saved.state === "completed" ? "Done" : PROGRESS_LABEL[saved.progress];
    setAnnouncement(`${job.customer_name ?? "Customer"}: ${step}`);
    // replace() drops the list of a refresh that still runs (it is older than this step). That
    // refresh had a reason, e.g. another job was cancelled: ask again.
    if (refreshing.current) void refresh();
  }

  function onProblem(job: Job, message: string, reloadList: boolean) {
    setProblem(message);
    if (!reloadList) return;
    tapped.current = job.booking_id;
    void refresh();
  }

  return (
    <div className="flex w-full max-w-2xl flex-col gap-4">
      <h1 ref={pageHeading} tabIndex={-1} className="text-2xl font-semibold tracking-tight outline-none">
        Jobs
      </h1>
      {jobs.status === "loading" && (
        // Skeleton rows while we wait (UX-DR25).
        <div aria-busy="true" aria-label="Loading jobs" className="flex flex-col gap-3">
          <div className="h-56 animate-pulse rounded-lg bg-muted" />
          <div className="h-56 animate-pulse rounded-lg bg-muted" />
        </div>
      )}
      {(jobs.status === "failed" || jobs.status === "not_found") && <LoadFailed onRetry={reload} />}
      {jobs.status === "ready" && (
        <>
          {/* Always in the page (sr-only while empty, not display:none), so a screen reader hears
              the text when it appears. */}
          <p role="status" className={mayBeOld ? "text-sm text-muted-foreground" : "sr-only"}>
            {mayBeOld && "Could not update. This list may be old."}
            {announcement && <span className="sr-only">{announcement}</span>}
          </p>
          {/* sticky: a tap on the last job of a long list still shows it. */}
          {problem && (
            <p role="alert" className="sticky top-2 z-10 rounded-lg border bg-card p-3 text-sm text-destructive">
              {problem}
            </p>
          )}
          {mayBeOld && (
            <Button variant="outline" className="self-start" onClick={() => void refresh()}>
              Try again
            </Button>
          )}
          {jobs.data.jobs.length === 0 && <p className="text-muted-foreground">No jobs in the next 7 days.</p>}
          {jobs.data.jobs.map((job) => (
            <JobCard key={job.booking_id} job={job} timeZone={jobs.data.timezone}>
              <JobSteps
                job={job}
                onStart={onStart}
                onSaved={(saved) => onSaved(job, saved)}
                onProblem={(message, reloadList) => onProblem(job, message, reloadList)}
              />
            </JobCard>
          ))}
        </>
      )}
    </div>
  );
}

// children: the step buttons.
function JobCard({ job, timeZone, children }: { job: Job; timeZone: string; children: ReactNode }) {
  const id = headingId(job.booking_id);
  const who = job.customer_name ?? "customer"; // a screen reader hears whom each button is for
  return (
    <article aria-labelledby={id} className="flex flex-col gap-3 rounded-lg border bg-card p-4">
      <h2 id={id} tabIndex={-1} className="text-lg font-semibold outline-none">
        {formatDate(localDate(job.starts_at, timeZone))}, {formatClockRange(job.starts_at, job.ends_at, timeZone)}
      </h2>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
        <Detail label="Service">{job.service_name}</Detail>
        <Detail label="Customer">{job.customer_name}</Detail>
        <Detail label="Phone">{job.customer_phone}</Detail>
        <Detail label="Address">{job.address}</Detail>
        <Detail label="Problem">{job.problem}</Detail>
        <Detail label="Price">from {formatRupees(job.price_paise)}</Detail>
        <Detail label="Progress">{PROGRESS_LABEL[job.progress]}</Detail>
      </dl>
      {(job.customer_phone || job.address) && (
        <div className="flex flex-wrap gap-2">
          {job.customer_phone && (
            <Button asChild className="min-h-11 flex-1">
              <a href={`tel:${job.customer_phone}`} aria-label={`Call ${who}`}>
                <Phone aria-hidden="true" />
                Call
              </a>
            </Button>
          )}
          {job.address && (
            <Button asChild variant="outline" className="min-h-11 flex-1">
              {/* noreferrer: the map site does not learn which page the person came from. */}
              <a href={mapLink(job.address)} target="_blank" rel="noreferrer" aria-label={`Open map for ${who}`}>
                <MapPin aria-hidden="true" />
                Open map
              </a>
            </Button>
          )}
        </div>
      )}
      {children}
    </article>
  );
}

// One line of the card. Nothing saved: "Not given", so the Technician knows it is not a fault.
function Detail({ label, children }: { label: string; children: ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      {/* pre-line: an address typed on several lines keeps them. */}
      <dd className="break-words whitespace-pre-line">{children || "Not given"}</dd>
    </>
  );
}
