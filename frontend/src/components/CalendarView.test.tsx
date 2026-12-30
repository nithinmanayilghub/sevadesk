// Tests for CalendarView (story 5.4, FR-26, UX-DR14): the day and week views of the Calendar.
// The API is mocked; "desktop" is a stubbed matchMedia("(min-width: 1024px)").
import { fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import type { Permission } from "@/lib/pages";
import { PermissionsProvider } from "@/lib/permissions";
import { CalendarView } from "./CalendarView";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);

type Calendar = components["schemas"]["CalendarOut"];
type Row = components["schemas"]["CalendarBooking"];

const JOB: Row = {
  booking_id: "b-1",
  state: "confirmed",
  actions: ["cancel", "complete"],
  starts_at: "2026-11-30T04:30:00Z", // Mon 10:00 in India
  ends_at: "2026-11-30T05:30:00Z",
  price_paise: 49900,
  service_name: "Fan repair",
  technician_email: "ravi@example.com",
  customer_name: "Asha",
  customer_phone: "+919876543210",
  progress: "not_started",
};

function calendar(changes: Partial<Calendar> = {}): Calendar {
  return { timezone: "Asia/Kolkata", start: "2026-11-30", day: "2026-11-30", days: 1, bookings: [JOB], ...changes };
}

function serve(answer: Calendar = calendar()) {
  GET.mockImplementation((() => Promise.resolve({ data: answer, response: new Response() })) as never);
}

function desktop(matches: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({ matches: matches && query === "(min-width: 1024px)" }));
}

// The query of the newest GET /api/v1/calendar call.
function lastQuery() {
  const calls = GET.mock.calls as unknown as [string, { params: { query: Record<string, string> } }][];
  return calls.filter(([path]) => path === "/api/v1/calendar").at(-1)![1].params.query;
}

function renderView(permissions: Permission[] = ["see_own_bookings"]) {
  render(
    <PermissionsProvider permissions={permissions}>
      <CalendarView />
    </PermissionsProvider>,
  );
}

beforeEach(() => {
  GET.mockReset();
  serve();
  desktop(false);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

test("default view is day on mobile, for the Business today", async () => {
  renderView();
  await screen.findByText("Fan repair");
  expect(GET).toHaveBeenCalledTimes(1);
  expect(lastQuery()).toEqual({ view: "day" });
});

test("default view is week on desktop, fetched once", async () => {
  desktop(true);
  serve(calendar({ days: 7 }));
  renderView();
  await screen.findByText("Fan repair");
  expect(GET).toHaveBeenCalledTimes(1);
  expect(lastQuery()).toEqual({ view: "week" });
});

test("shows a loading placeholder while the calendar loads", () => {
  GET.mockImplementation((() => new Promise(() => {})) as never);
  renderView();
  expect(screen.getByLabelText("Loading calendar")).toHaveAttribute("aria-busy", "true");
});

test("next moves one day in day view", async () => {
  renderView();
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Next day" }));
  expect(lastQuery()).toEqual({ view: "day", day: "2026-12-01" });
});

test("next moves seven days in week view", async () => {
  desktop(true);
  serve(calendar({ days: 7 }));
  renderView();
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Next week" }));
  expect(lastQuery()).toEqual({ view: "week", day: "2026-12-07" });
});

test("today goes back to the server's today", async () => {
  renderView();
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Next day" }));
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Today" }));
  expect(lastQuery()).toEqual({ view: "day" });
});

test("a view switch keeps the chosen day (Wed, then Week, then Day is Wed again)", async () => {
  renderView();
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Next day" }));
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Next day" }));
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Week" }));
  expect(lastQuery()).toEqual({ view: "week", day: "2026-12-02" });
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Day" }));
  expect(lastQuery()).toEqual({ view: "day", day: "2026-12-02" });
});

test("a week jump from today keeps the weekday (final review)", async () => {
  // Regression: with no day chosen yet, Previous week moved from the week's Monday, so the
  // Day view then showed last Monday instead of last Wednesday.
  desktop(true);
  serve(calendar({ days: 7, day: "2026-12-02" })); // today is Wed 2 Dec
  renderView();
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Previous week" }));
  expect(lastQuery()).toEqual({ view: "week", day: "2026-11-25" });
  await screen.findByText("Fan repair");
  fireEvent.click(screen.getByRole("button", { name: "Day" }));
  expect(lastQuery()).toEqual({ view: "day", day: "2026-11-25" });
});

test("the pressed view button says which view is on", async () => {
  renderView();
  await screen.findByText("Fan repair");
  expect(screen.getByRole("button", { name: "Day" })).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByRole("button", { name: "Week" })).toHaveAttribute("aria-pressed", "false");
});

test("each day of the week has a heading", async () => {
  desktop(true);
  serve(calendar({ days: 7 }));
  renderView();
  const headings = await screen.findAllByRole("heading", { level: 2 });
  expect(headings).toHaveLength(7);
  expect(headings[0]).toHaveTextContent("Mon, 30 Nov");
  expect(headings[6]).toHaveTextContent("Sun, 6 Dec");
});

test("a block shows the time range, service, customer, and status", async () => {
  renderView();
  const block = await screen.findByRole("button", { name: /Fan repair/ });
  expect(block).toHaveTextContent("10:00 am – 11:00 am");
  expect(block).toHaveTextContent("Asha");
  expect(block).toHaveTextContent("Confirmed");
  expect(block.querySelector("svg")).not.toBeNull(); // an icon, not color alone
});

test("a block without a customer name shows the phone", async () => {
  serve(calendar({ bookings: [{ ...JOB, customer_name: null }] }));
  renderView();
  expect(await screen.findByRole("button", { name: /Fan repair/ })).toHaveTextContent("+919876543210");
});

test("a requested block has a dashed border; a confirmed one does not", async () => {
  serve(calendar({ bookings: [JOB, { ...JOB, booking_id: "b-2", state: "requested", actions: [], service_name: "AC service" }] }));
  renderView();
  expect(await screen.findByRole("button", { name: /AC service/ })).toHaveClass("border-dashed");
  expect(screen.getByRole("button", { name: /Fan repair/ })).not.toHaveClass("border-dashed");
});

test("a job sits under its own Business day", async () => {
  desktop(true);
  // Tue 1 Dec 00:30 in India is still Mon 30 Nov in UTC.
  const tuesday = { ...JOB, starts_at: "2026-11-30T19:00:00Z", ends_at: "2026-11-30T20:00:00Z" };
  serve(calendar({ days: 7, bookings: [tuesday] }));
  renderView();
  const day = (await screen.findByRole("heading", { name: "Tue, 1 Dec" })).closest("section")!;
  expect(within(day).getByText("Fan repair")).toBeInTheDocument();
});

test("an empty day says so", async () => {
  serve(calendar({ bookings: [] }));
  renderView();
  expect(await screen.findByText("No jobs.")).toBeInTheDocument();
});

test("a failed load shows Try again, which loads again", async () => {
  GET.mockImplementationOnce((() =>
    Promise.resolve({ data: undefined, response: new Response(null, { status: 500 }) })) as never);
  renderView();
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Fan repair")).toBeInTheDocument();
});

// ---------------------------------------------------------------- the detail sheet (task 5)

const TEAM: Permission[] = ["use_inbox_and_bookings", "see_own_bookings"];
const POST = vi.mocked(api.POST);
const STALE = "This Booking is cancelled now, so it can't be changed. Refresh to see the latest.";

test("tapping a block opens its detail sheet", async () => {
  renderView();
  fireEvent.click(await screen.findByRole("button", { name: /Fan repair/ }));
  expect(await screen.findByRole("dialog")).toHaveTextContent("ravi@example.com");
});

test("a block shows how far the job is, and Completed after a complete", async () => {
  serve(calendar({ bookings: [{ ...JOB, progress: "on_the_way" }] }));
  POST.mockImplementation((() =>
    Promise.resolve({ data: { ...JOB, state: "completed", actions: [] }, response: new Response() })) as never);
  renderView(TEAM);
  const block = await screen.findByRole("button", { name: /Fan repair/ });
  expect(block).toHaveTextContent("On the way");
  fireEvent.click(block);
  fireEvent.click(await screen.findByRole("button", { name: "Mark completed" }));
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: /Fan repair/ })).toHaveTextContent("Completed");
});

test("after a complete, the block shows the new state without a reload", async () => {
  POST.mockImplementation((() =>
    Promise.resolve({ data: { ...JOB, state: "completed", actions: [] }, response: new Response() })) as never);
  renderView(TEAM);
  fireEvent.click(await screen.findByRole("button", { name: /Fan repair/ }));
  fireEvent.click(await screen.findByRole("button", { name: "Mark completed" }));
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(screen.getByRole("button", { name: /Fan repair/ })).toHaveTextContent("Completed");
  expect(GET).toHaveBeenCalledTimes(1);
  // The new actions came with the answer too: reopened, the job has no buttons.
  fireEvent.click(screen.getByRole("button", { name: /Fan repair/ }));
  await screen.findByRole("dialog");
  expect(screen.queryByRole("button", { name: "Mark completed" })).not.toBeInTheDocument();
});

test("after a 409 the sheet shows the fresh state, no actions, and the message", async () => {
  POST.mockImplementation((() =>
    Promise.resolve({
      data: undefined,
      error: { error: { code: "booking_state_changed", message: STALE } },
      response: new Response(null, { status: 409 }),
    })) as never);
  renderView(TEAM);
  fireEvent.click(await screen.findByRole("button", { name: /Fan repair/ }));
  serve(calendar({ bookings: [{ ...JOB, state: "cancelled", actions: [] }] })); // someone cancelled it first
  fireEvent.click(await screen.findByRole("button", { name: "Mark completed" }));
  const sheet = await screen.findByRole("dialog");
  await vi.waitFor(() => expect(sheet).toHaveTextContent("Cancelled"));
  expect(within(sheet).getByRole("alert")).toHaveTextContent(STALE);
  expect(within(sheet).queryByRole("button", { name: "Mark completed" })).not.toBeInTheDocument();
});

test("the sheet closes when its job is gone after a reload", async () => {
  POST.mockImplementation((() =>
    Promise.resolve({
      data: undefined,
      error: { error: { code: "booking_state_changed", message: STALE } },
      response: new Response(null, { status: 409 }),
    })) as never);
  renderView(TEAM);
  fireEvent.click(await screen.findByRole("button", { name: /Fan repair/ }));
  serve(calendar({ bookings: [] })); // e.g. the Customer was deleted meanwhile
  fireEvent.click(await screen.findByRole("button", { name: "Mark completed" }));
  await vi.waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
});

test("Owner and Staff get New booking", async () => {
  renderView(["use_inbox_and_bookings", "see_own_bookings"]);
  expect(await screen.findByRole("button", { name: "New booking" })).toBeInTheDocument();
});
