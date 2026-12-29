// Tests for JobsView (Story 9.1, FR-32): the Jobs page, a person's own jobs.
// The API is mocked. "Coming back" = a visibilitychange event while the page is visible.
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { mapLink } from "@/lib/mapLink";
import { JobsView } from "./JobsView";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn() } }));
const GET = vi.mocked(api.GET);

type Jobs = components["schemas"]["JobsOut"];
type Job = Jobs["jobs"][number];

const JOB: Job = {
  booking_id: "b-1",
  starts_at: "2026-11-30T04:30:00Z", // Mon 10:00 in India
  ends_at: "2026-11-30T05:30:00Z",
  service_name: "Fan repair",
  price_paise: 49900,
  customer_name: "Asha",
  customer_phone: "+919876543210",
  address: "12 MG Road, Pune",
  problem: "Fan noise",
  progress: "not_started",
  steps: ["on_the_way", "started", "done"],
};
const OLD_LIST = "Could not update. This list may be old.";

const good = (...jobs: Job[]) => ({ data: { timezone: "Asia/Kolkata", jobs } satisfies Jobs, response: new Response() });
const bad = (status = 500) => ({ error: {}, response: new Response(null, { status }) });

function answerOnce(answer: unknown) {
  GET.mockImplementationOnce((() => Promise.resolve(answer)) as never);
}

// A request that waits until the test answers it, or until the page aborts it.
function hold() {
  let answer!: (value: unknown) => void;
  GET.mockImplementationOnce(((_path: string, options?: { signal?: AbortSignal }) =>
    new Promise((resolve, reject) => {
      answer = resolve;
      options?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
    })) as never);
  return (value: unknown) => act(async () => answer(value));
}

async function comeBack(visibility: "visible" | "hidden" = "visible") {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(visibility);
  await act(async () => {
    document.dispatchEvent(new Event("visibilitychange"));
  });
}

async function renderWith(...jobs: Job[]) {
  answerOnce(good(...jobs));
  render(<JobsView />);
  await screen.findAllByRole("article");
}

beforeEach(() => {
  GET.mockReset();
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

// --- one job ---

test("shows every detail of a job", async () => {
  await renderWith(JOB);
  const job = screen.getByRole("article");
  for (const text of [
    "Mon, 30 Nov",
    "10:00 am – 11:00 am",
    "Fan repair",
    "Asha",
    "+919876543210",
    "12 MG Road, Pune",
    "Fan noise",
    "from ₹499",
  ]) {
    expect(job).toHaveTextContent(text);
  }
  expect(job).not.toHaveTextContent("Not given");
});

test("missing name, phone, address and problem show Not given, with no buttons", async () => {
  await renderWith({ ...JOB, customer_name: null, customer_phone: null, address: null, problem: null });
  expect(screen.getAllByText("Not given")).toHaveLength(4);
  expect(screen.queryByRole("link")).not.toBeInTheDocument();
});

test("Call opens the phone app; Open map opens the address in a new tab", async () => {
  await renderWith(JOB);
  const call = screen.getByRole("link", { name: "Call Asha" });
  expect(call).toHaveTextContent(/^Call$/);
  expect(call).toHaveAttribute("href", "tel:+919876543210");
  const map = screen.getByRole("link", { name: "Open map for Asha" });
  expect(map).toHaveTextContent(/^Open map$/);
  expect(map).toHaveAttribute("href", mapLink("12 MG Road, Pune"));
  expect(map).toHaveAttribute("target", "_blank");
  expect(map).toHaveAttribute("rel", "noreferrer");
  for (const link of [call, map]) expect(link).toHaveClass("min-h-11"); // 44px (UX-DR31)
});

test("each button shows only when its own detail is there", async () => {
  await renderWith(
    { ...JOB, booking_id: "b-1", address: null },
    { ...JOB, booking_id: "b-2", customer_phone: null, customer_name: null },
  );
  const [noAddress, noPhone] = screen.getAllByRole("article").map((job) => within(job));
  expect(noAddress.getAllByRole("link").map((link) => link.textContent)).toEqual(["Call"]);
  expect(noPhone.getAllByRole("link").map((link) => link.textContent)).toEqual(["Open map"]);
  expect(noPhone.getByRole("link", { name: "Open map for customer" })).toBeInTheDocument();
});

test("jobs keep the server's order", async () => {
  await renderWith({ ...JOB, booking_id: "b-1", service_name: "First" }, { ...JOB, booking_id: "b-2", service_name: "Second" });
  const [first, second] = screen.getAllByRole("article");
  expect(first).toHaveTextContent("First");
  expect(second).toHaveTextContent("Second");
});

// --- the page states ---

test("loading shows Skeleton rows", () => {
  hold();
  render(<JobsView />);
  expect(screen.getByLabelText("Loading jobs")).toHaveAttribute("aria-busy", "true");
});

test.each([500, 404])("a failed load (%i) shows Try again, and a tap loads again", async (status) => {
  answerOnce(bad(status));
  render(<JobsView />);
  const retry = await screen.findByRole("button", { name: "Try again" });
  answerOnce(good(JOB));
  fireEvent.click(retry);
  expect(await screen.findByText("Fan repair")).toBeInTheDocument();
});

test("no jobs shows the empty text", async () => {
  answerOnce(good());
  render(<JobsView />);
  expect(await screen.findByText("No jobs in the next 7 days.")).toBeInTheDocument();
});

// --- coming back to the page ---

test("coming back loads again, so a cancelled job goes away", async () => {
  await renderWith(JOB);
  answerOnce(good());
  await comeBack();
  expect(screen.queryByText("Fan repair")).not.toBeInTheDocument();
  expect(screen.getByText("No jobs in the next 7 days.")).toBeInTheDocument();
});

test("leaving the page asks nothing", async () => {
  await renderWith(JOB);
  await comeBack("hidden");
  expect(GET).toHaveBeenCalledTimes(1);
});

test("coming back after a failed first load loads again", async () => {
  answerOnce(bad());
  render(<JobsView />);
  await screen.findByRole("button", { name: "Try again" });
  answerOnce(good(JOB));
  await comeBack();
  expect(await screen.findByText("Fan repair")).toBeInTheDocument();
});

test("a failed reload keeps the jobs and says the list may be old, until a good one", async () => {
  // A weak signal must not take the address away from a Technician on the road.
  await renderWith(JOB);
  answerOnce(bad());
  await comeBack();
  expect(screen.getByText("12 MG Road, Pune")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(OLD_LIST);
  answerOnce(good(JOB));
  await comeBack();
  expect(screen.queryByText(OLD_LIST)).not.toBeInTheDocument();
});

test("a 401 shows no line: the browser is on its way to log-in", async () => {
  await renderWith(JOB);
  answerOnce(bad(401));
  await comeBack();
  expect(screen.queryByText(OLD_LIST)).not.toBeInTheDocument();
});

test("two returns: the newer answer wins when the older one comes first", async () => {
  await renderWith(JOB);
  const answerFirst = hold();
  await comeBack();
  const answerSecond = hold();
  await comeBack();
  await answerFirst(good(JOB)); // from before the cancel
  await answerSecond(good()); // the job is cancelled
  expect(screen.queryByText("Fan repair")).not.toBeInTheDocument();
});

test("two returns: the newer answer wins when the older one comes last", async () => {
  await renderWith(JOB);
  const answerFirst = hold();
  await comeBack();
  const answerSecond = hold();
  await comeBack();
  await answerSecond(good()); // the job is cancelled
  await answerFirst(good(JOB)); // from before the cancel, and late
  expect(screen.queryByText("Fan repair")).not.toBeInTheDocument();
});

test("Try again beside the old-list line loads again, and keeps the jobs meanwhile", async () => {
  await renderWith(JOB);
  // The empty status line is in the page before it is needed, and not hidden from screen readers:
  // only then do they read the text when it appears.
  expect(screen.getByRole("status")).toBeEmptyDOMElement();
  expect(screen.getByRole("status")).not.toHaveClass("empty:hidden");
  answerOnce(bad());
  await comeBack();
  const answer = hold();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(screen.getByText("12 MG Road, Pune")).toBeInTheDocument();
  await answer(good({ ...JOB, address: "7 Park Street, Pune" }));
  expect(screen.getByText("7 Park Street, Pune")).toBeInTheDocument();
  expect(screen.queryByText(OLD_LIST)).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
});

test("two returns: a late failure of the older one does not say the list is old", async () => {
  await renderWith(JOB);
  const answerFirst = hold();
  await comeBack();
  const answerSecond = hold();
  await comeBack();
  await answerSecond(good(JOB));
  await answerFirst(bad());
  expect(screen.queryByText(OLD_LIST)).not.toBeInTheDocument();
});

test("a reload that hangs counts as failed after 10 s", async () => {
  await renderWith(JOB);
  vi.useFakeTimers();
  hold();
  await comeBack();
  expect(screen.queryByText(OLD_LIST)).not.toBeInTheDocument();
  await act(() => vi.advanceTimersByTimeAsync(10_000));
  expect(screen.getByText("Fan repair")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent(OLD_LIST);
});
