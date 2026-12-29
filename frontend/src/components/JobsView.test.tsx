// Tests for JobsView (Story 9.1, FR-32): the Jobs page, a person's own jobs.
// Story 9.2 adds the steps (FR-33); the buttons themselves are tested in JobSteps.test.tsx.
// The API is mocked. "Coming back" = a visibilitychange event while the page is visible.
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { mapLink } from "@/lib/mapLink";
import { JobsView } from "./JobsView";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);
const POST = vi.mocked(api.POST);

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
  POST.mockReset();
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

// --- the steps (Story 9.2) ---

const BINA: Job = { ...JOB, booking_id: "b-2", customer_name: "Bina", service_name: "Tap repair" };
const CANCELLED = "This booking was cancelled.";

function stepAnswer(answer: { data?: unknown; error?: unknown; response: Response }) {
  POST.mockResolvedValueOnce(answer as never);
}
const saved = (booking_id: string, progress: Job["progress"], steps: Job["steps"], state = "confirmed") => ({
  data: { booking_id, state, progress, steps },
  response: new Response(),
});
const refused = (message: string) => ({
  error: { error: { code: "job_step_refused", message } },
  response: new Response(null, { status: 409 }),
});
// focus() first: a real tap on a button focuses it, and fireEvent.click does not.
async function tap(name: string) {
  const button = screen.getByRole("button", { name });
  button.focus();
  await act(async () => void fireEvent.click(button));
}
const card = (name: RegExp) => screen.getAllByRole("article").find((one) => name.test(one.textContent ?? ""))!;

test("shows the progress as text", async () => {
  await renderWith(
    JOB,
    { ...BINA, progress: "on_the_way", steps: ["started", "done"] },
    { ...JOB, booking_id: "b-3", customer_name: "Chetan", progress: "started", steps: ["done"] },
  );
  const rows = screen.getAllByText("Progress").map((label) => label.nextElementSibling?.textContent);
  expect(rows).toEqual(["Not started", "On the way", "Started"]);
});

test("a saved step changes only its own job, with no new load", async () => {
  await renderWith(JOB, BINA);
  stepAnswer(saved("b-1", "on_the_way", ["started", "done"]));
  await tap("On the way for Asha");
  expect(screen.queryByRole("button", { name: "On the way for Asha" })).not.toBeInTheDocument();
  expect(within(card(/Asha/)).getByText("On the way")).toBeInTheDocument(); // the Progress row
  expect(screen.getByRole("button", { name: "On the way for Bina" })).toBeInTheDocument();
  expect(within(card(/Bina/)).getByText("Not started")).toBeInTheDocument();
  expect(GET).toHaveBeenCalledTimes(1);
  expect(screen.getByRole("status")).toHaveTextContent("Asha: On the way"); // for a screen reader
});

test("Done removes the job; after the last one the empty text shows", async () => {
  await renderWith(JOB);
  stepAnswer(saved("b-1", "not_started", [], "completed"));
  await tap("Done for Asha");
  await tap("Yes");
  expect(screen.queryByRole("article")).not.toBeInTheDocument();
  expect(screen.getByText("No jobs in the next 7 days.")).toBeInTheDocument();
  expect(screen.getByRole("status")).toHaveTextContent("Asha: Done");
});

test("a cancelled job: the message stays after the reload removes the card", async () => {
  await renderWith(JOB, BINA);
  stepAnswer(refused(CANCELLED));
  answerOnce(good(BINA));
  await tap("Started for Asha");
  expect(screen.getAllByRole("article")).toHaveLength(1);
  expect(screen.getByRole("alert")).toHaveTextContent(CANCELLED);
});

test("a failed reload after a 409 keeps the jobs, and both lines show", async () => {
  await renderWith(JOB, BINA);
  stepAnswer(refused(CANCELLED));
  answerOnce(bad());
  await tap("Started for Asha");
  expect(screen.getAllByRole("article")).toHaveLength(2);
  expect(screen.getByRole("alert")).toHaveTextContent(CANCELLED);
  expect(screen.getByRole("status")).toHaveTextContent(OLD_LIST);
});

test("the next tap clears the old message", async () => {
  await renderWith(JOB, BINA);
  stepAnswer({ error: {}, response: new Response(null, { status: 500 }) });
  await tap("Started for Asha");
  expect(screen.getByRole("alert")).toHaveTextContent("Could not update the job. Try again.");
  expect(GET).toHaveBeenCalledTimes(1);
  stepAnswer(saved("b-2", "started", ["done"]));
  await tap("Started for Bina");
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

test("an older list cannot undo a saved step; the page loads once more", async () => {
  await renderWith(JOB);
  const answerOld = hold();
  await comeBack();
  const answerNew = hold();
  stepAnswer(saved("b-1", "on_the_way", ["started", "done"]));
  await tap("On the way for Asha");
  expect(GET).toHaveBeenCalledTimes(3);
  await answerOld(good(JOB)); // from before the tap
  expect(within(card(/Asha/)).getByText("On the way")).toBeInTheDocument();
  await answerNew(good({ ...JOB, progress: "on_the_way", steps: ["started", "done"] }));
  expect(within(card(/Asha/)).getByText("On the way")).toBeInTheDocument();
});

test("a saved step does not lose the reload that a 409 asked for", async () => {
  await renderWith(JOB, BINA);
  const answerOld = hold();
  stepAnswer(refused(CANCELLED));
  await tap("Started for Asha");
  const answerNew = hold();
  stepAnswer(saved("b-2", "started", ["done"]));
  await tap("Started for Bina");
  await answerOld(good(BINA));
  await answerNew(good({ ...BINA, progress: "started", steps: ["done"] }));
  expect(screen.getAllByRole("article")).toHaveLength(1);
  expect(within(card(/Bina/)).getByText("Started", { selector: "dd" })).toBeInTheDocument();
});

test("after a step, the focus goes to the heading of the card", async () => {
  await renderWith(JOB, BINA);
  stepAnswer(saved("b-2", "on_the_way", ["started", "done"]));
  await tap("On the way for Bina");
  expect(within(card(/Bina/)).getByRole("heading")).toHaveFocus();
});

test("when the card goes away, the focus goes to the page heading", async () => {
  await renderWith(JOB, BINA);
  stepAnswer(saved("b-1", "not_started", [], "completed"));
  await tap("Done for Asha");
  await tap("Yes");
  expect(screen.getByRole("heading", { name: "Jobs" })).toHaveFocus();

  stepAnswer(refused(CANCELLED));
  answerOnce(good());
  await tap("Started for Bina");
  expect(screen.getByRole("heading", { name: "Jobs" })).toHaveFocus();
});

test("coming back never takes the focus when nobody tapped a step", async () => {
  await renderWith(JOB);
  answerOnce(good());
  await comeBack();
  expect(document.body).toHaveFocus();
});

test("a list that arrives between the tap and its answer does not lose the focus", async () => {
  await renderWith(JOB, BINA);
  const answerList = hold();
  await comeBack();
  let answerStep!: (value: unknown) => void;
  POST.mockReturnValueOnce(new Promise((resolve) => (answerStep = resolve)) as never);
  await tap("On the way for Asha");
  await answerList(good(JOB, BINA)); // the button is still there, and has the focus
  await act(async () => answerStep(saved("b-1", "on_the_way", ["started", "done"])));
  expect(within(card(/Asha/)).getByRole("heading")).toHaveFocus();
});

test("the same for a refused tap: the focus goes to the page heading when the card goes away", async () => {
  await renderWith(JOB, BINA);
  const answerList = hold();
  await comeBack();
  let answerStep!: (value: unknown) => void;
  POST.mockReturnValueOnce(new Promise((resolve) => (answerStep = resolve)) as never);
  await tap("Started for Asha");
  await answerList(good(JOB, BINA));
  answerOnce(good(BINA));
  await act(async () => answerStep(refused(CANCELLED)));
  expect(screen.getByRole("heading", { name: "Jobs" })).toHaveFocus();
});
