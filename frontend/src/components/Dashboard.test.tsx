// Tests for the Dashboard (story 8.1, FR-28, UX-DR10/25): today at a glance, kept live by the
// shared 5 s poll. The server builds every list; this screen only shows and links them.
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { Dashboard } from "./Dashboard";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);
const POST = vi.mocked(api.POST);

type DashboardOut = components["schemas"]["DashboardOut"];
type Card = DashboardOut["waiting_requests"][number];

function card(id: string): Card {
  return {
    booking_id: id,
    customer_id: `cust-${id}`,
    conversation_id: `chat-${id}`,
    service_id: "s-1",
    service_name: "Fan repair",
    price_paise: 49900,
    starts_at: "2099-11-30T04:30:00Z",
    ends_at: "2099-11-30T05:30:00Z",
    expires_at: "2099-11-30T06:30:00Z",
    address: "12 MG Road, Pune",
    timezone: "Asia/Kolkata",
    actions: ["confirm", "change", "decline"],
    technicians: [{ membership_id: "t-1", email: "ravi@example.com" }],
    customer_name: `Customer ${id}`,
    customer_phone: null,
    problem: null,
  };
}

const JOB: DashboardOut["jobs_today"][number] = {
  booking_id: "j-1",
  state: "confirmed",
  actions: ["cancel", "complete"],
  starts_at: "2026-11-30T04:30:00Z", // 10:00 in India
  ends_at: "2026-11-30T05:30:00Z",
  price_paise: 49900,
  service_name: "AC service",
  technician_email: "ravi@example.com",
  customer_name: "Asha",
  customer_phone: "9876543210",
  progress: "not_started",
};

const HANDOFF: DashboardOut["handoffs"][number] = {
  conversation_id: "c1",
  state: "handoff",
  last_message_preview: "Can you give a discount?",
  last_message_at: "2026-11-29T18:00:00Z",
  booking_badge: null,
};

function dashboard(changes: Partial<DashboardOut> = {}): DashboardOut {
  return {
    timezone: "Asia/Kolkata",
    today: "2026-11-30",
    jobs_today: [JOB],
    waiting_requests: [card("b1")],
    handoffs: [HANDOFF],
    new_chats_this_week: 12,
    confirmed_bookings_this_week: 3,
    ...changes,
  };
}

const answer = (data: unknown, status = 200) =>
  ({ data, error: undefined, response: new Response(null, { status }) }) as never;

beforeEach(() => {
  GET.mockReset();
  POST.mockReset();
});

test("shows skeleton rows first, then the sections", async () => {
  let finish: (value: never) => void = () => {};
  GET.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)) as never);
  render(<Dashboard />);
  expect(screen.getByLabelText("Loading")).toHaveAttribute("aria-busy", "true");

  await act(async () => finish(answer(dashboard())));

  expect(screen.getByRole("link", { name: /1 Jobs today/ })).toHaveAttribute("href", "/app/calendar");
  // Every tile opens its details (FR-28): the waiting requests are on this page, under "Needs action".
  expect(screen.getByRole("link", { name: /1 Waiting/ })).toHaveAttribute("href", "#needs-action");
  expect(screen.getByRole("link", { name: /12 Chats this week/ })).toHaveAttribute("href", "/app/inbox");
  expect(screen.getByRole("link", { name: /3 Bookings this week/ })).toHaveAttribute("href", "/app/calendar");
});

test("two waiting requests each get their own card", async () => {
  GET.mockResolvedValue(answer(dashboard({ waiting_requests: [card("b1"), card("b2")] })));
  render(<Dashboard />);

  expect(await screen.findAllByRole("heading", { name: "Booking Request" })).toHaveLength(2);
  expect(screen.getAllByRole("button", { name: /Confirm/ })).toHaveLength(2);
  expect(screen.getByRole("link", { name: "Open chat with Customer b2" })).toHaveAttribute(
    "href",
    "/app/inbox/chat-b2",
  );
});

test("a Handoff chat links to its conversation", async () => {
  GET.mockResolvedValue(answer(dashboard()));
  render(<Dashboard />);

  const link = await screen.findByRole("link", { name: /Can you give a discount\?/ });
  expect(link).toHaveAttribute("href", "/app/inbox/c1");
  expect(within(link).getByText("Needs Human")).toBeInTheDocument();
});

test("tapping a job opens its detail sheet", async () => {
  GET.mockResolvedValue(answer(dashboard()));
  render(<Dashboard />);

  fireEvent.click(await screen.findByRole("button", { name: /AC service/ }));

  const sheet = await screen.findByRole("dialog");
  expect(within(sheet).getByText("Booking details")).toBeInTheDocument();
});

test("shows no revenue", async () => {
  GET.mockResolvedValue(answer(dashboard()));
  render(<Dashboard />);
  await screen.findByText(/1 Waiting/);

  expect(screen.queryByText(/revenue|earned|total/i)).not.toBeInTheDocument();
});

test("nothing to do says so", async () => {
  GET.mockResolvedValue(answer(dashboard({ jobs_today: [], waiting_requests: [], handoffs: [] })));
  render(<Dashboard />);

  expect(await screen.findByText("Nothing needs you right now.")).toBeInTheDocument();
});

test("a confirmed request leaves after reload", async () => {
  GET.mockResolvedValueOnce(answer(dashboard())).mockResolvedValue(answer(dashboard({ waiting_requests: [] })));
  POST.mockResolvedValue(answer({ booking_id: "b1" }));
  render(<Dashboard />);

  fireEvent.click(await screen.findByRole("button", { name: /Confirm/ }));

  await screen.findByText(/0 Waiting/);
  expect(screen.queryByRole("heading", { name: "Booking Request" })).not.toBeInTheDocument();
});

describe("polling", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  // Let time pass, inside act() so React applies the answers.
  async function wait(ms = 0) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  test("polls every 5 s and shows new data", async () => {
    GET.mockResolvedValueOnce(answer(dashboard())).mockResolvedValue(answer(dashboard({ new_chats_this_week: 13 })));
    render(<Dashboard />);
    await wait();
    expect(screen.getByText(/12 Chats this week/)).toBeInTheDocument();

    await wait(5000);

    expect(GET).toHaveBeenLastCalledWith("/api/v1/dashboard", { signal: expect.any(AbortSignal) });
    expect(screen.getByText(/13 Chats this week/)).toBeInTheDocument();
  });

  test("a job that is on the way gets its pill with the next poll", async () => {
    const moving = dashboard({ jobs_today: [{ ...JOB, progress: "on_the_way" }] });
    GET.mockResolvedValueOnce(answer(dashboard())).mockResolvedValue(answer(moving));
    render(<Dashboard />);
    await wait();
    // Every job here is confirmed, so a "Confirmed" pill on each row would say nothing.
    const row = screen.getByRole("button", { name: /AC service/ });
    expect(row).not.toHaveTextContent(/On the way|Confirmed/);

    await wait(5000);

    expect(screen.getByRole("button", { name: /AC service/ })).toHaveTextContent("On the way");
  });

  test("shows Reconnecting… after 3 failed polls", async () => {
    GET.mockResolvedValueOnce(answer(dashboard())).mockResolvedValue(answer(undefined, 503));
    render(<Dashboard />);
    await wait();

    await wait(15000);

    expect(screen.getByText("Reconnecting…")).toBeInTheDocument();
  });
});

test("Open chat is a full-size tap target", async () => {
  GET.mockResolvedValue(answer(dashboard()));
  render(<Dashboard />);

  expect(await screen.findByRole("link", { name: "Open chat with Customer b1" })).toHaveClass("min-h-11");
});

describe("a poll and a tap at the same time", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  async function wait(ms = 0) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  test("a poll that started before Confirm never brings the request back", async () => {
    let finishPoll: (value: never) => void = () => {};
    GET.mockResolvedValueOnce(answer(dashboard())) // first load
      .mockImplementationOnce((() => new Promise((resolve) => (finishPoll = resolve))) as never) // slow poll
      .mockResolvedValue(answer(dashboard({ waiting_requests: [] }))); // the reload after Confirm
    POST.mockResolvedValue(answer({ booking_id: "b1" }));
    render(<Dashboard />);
    await wait();
    await wait(5000); // the poll starts and hangs

    fireEvent.click(screen.getByRole("button", { name: /Confirm/ }));
    await wait();
    expect(screen.getByText("0 Waiting")).toBeInTheDocument();

    finishPoll(answer(dashboard())); // the old answer, from before the Confirm
    await wait();

    expect(screen.getByText("0 Waiting")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Booking Request" })).not.toBeInTheDocument();
  });
});
