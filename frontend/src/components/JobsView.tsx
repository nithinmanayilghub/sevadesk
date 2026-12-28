"use client";
// JobsView (Story 9.1, FR-32): the jobs assigned to the person who is logged in, on one phone page.
// - The backend picks the jobs (own, confirmed, up to 7 days ahead). This file only draws them.
// - A missing detail says "Not given", and its button (Call, Open map) is not shown.
// - The page loads again when the person comes back to it, so a cancelled job goes away.
//   A Technician is often on a weak signal: if that reload fails, the jobs STAY on screen (the
//   address is still needed), and a line says that the list may be old, with a Try again button.
//   refresh() is here and not in useLoad, because useLoad's reload() removes the old data when it
//   fails. Only this page must keep it.
// Every time is on the Business clock (UX-DR4).
import { MapPin, Phone } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useId, useRef, useState } from "react";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { Button } from "@/components/ui/button";
import { mapLink } from "@/lib/mapLink";
import { formatRupees } from "@/lib/money";
import { formatClockRange, formatDate, localDate } from "@/lib/time";
import { useLoad } from "@/lib/useLoad";
import { LoadFailed } from "./LoadFailed";

type Jobs = components["schemas"]["JobsOut"];
type Job = Jobs["jobs"][number];

// A reload that takes longer counts as failed. Without a limit, a hung request would leave an old
// list on screen with no warning.
const REFRESH_TIMEOUT_MS = 10_000;

export function JobsView() {
  const jobs = useLoad<Jobs>(() => api.GET("/api/v1/jobs"), []);
  const { status, reload, reserve } = jobs;
  const [mayBeOld, setMayBeOld] = useState(false);
  // The number of the newest refresh. Only that one may change the screen.
  const newest = useRef(0);

  const refresh = useCallback(async () => {
    if (status !== "ready") {
      reload(); // no jobs on screen to keep: the normal load, with its own states
      return;
    }
    const run = ++newest.current;
    const put = reserve(); // does nothing if a normal load started meanwhile
    const request = new AbortController();
    const timer = setTimeout(() => request.abort(), REFRESH_TIMEOUT_MS);
    const answer = await api
      .GET("/api/v1/jobs", { signal: request.signal })
      .catch(() => null) // network down, or too slow
      .finally(() => clearTimeout(timer));
    if (run !== newest.current) return; // a newer refresh started: it decides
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

  return (
    <div className="flex w-full max-w-2xl flex-col gap-4">
      <h1 className="text-2xl font-semibold tracking-tight">Jobs</h1>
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
          </p>
          {mayBeOld && (
            <Button variant="outline" className="self-start" onClick={() => void refresh()}>
              Try again
            </Button>
          )}
          {jobs.data.jobs.length === 0 && <p className="text-muted-foreground">No jobs in the next 7 days.</p>}
          {jobs.data.jobs.map((job) => (
            <JobCard key={job.booking_id} job={job} timeZone={jobs.data.timezone} />
          ))}
        </>
      )}
    </div>
  );
}

function JobCard({ job, timeZone }: { job: Job; timeZone: string }) {
  const headingId = useId();
  const who = job.customer_name ?? "customer"; // a screen reader hears whom each button is for
  return (
    <article aria-labelledby={headingId} className="flex flex-col gap-3 rounded-lg border bg-card p-4">
      <h2 id={headingId} className="text-lg font-semibold">
        {formatDate(localDate(job.starts_at, timeZone))}, {formatClockRange(job.starts_at, job.ends_at, timeZone)}
      </h2>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
        <Detail label="Service">{job.service_name}</Detail>
        <Detail label="Customer">{job.customer_name}</Detail>
        <Detail label="Phone">{job.customer_phone}</Detail>
        <Detail label="Address">{job.address}</Detail>
        <Detail label="Problem">{job.problem}</Detail>
        <Detail label="Price">from {formatRupees(job.price_paise)}</Detail>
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
