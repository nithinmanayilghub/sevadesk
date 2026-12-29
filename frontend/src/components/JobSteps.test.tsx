// Tests for JobSteps (Story 9.2, FR-33): the step buttons of one job, and the Done dialog.
// The API is mocked. The server decides which steps are possible (job.steps).
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { JobSteps } from "./JobSteps";

vi.mock("@/api/client", () => ({ api: { POST: vi.fn() } }));
const POST = vi.mocked(api.POST);

type Job = components["schemas"]["JobOut"];

const JOB: Job = {
  booking_id: "b-1",
  starts_at: "2026-11-30T04:30:00Z",
  ends_at: "2026-11-30T05:30:00Z",
  service_name: "Fan repair",
  price_paise: 49900,
  customer_name: "Asha",
  customer_phone: null,
  address: null,
  problem: null,
  progress: "not_started",
  steps: ["on_the_way", "started", "done"],
};
const SAVED = { booking_id: "b-1", state: "confirmed", progress: "on_the_way", steps: ["started", "done"] };
const FAILED = "Could not update the job. Try again.";

const onStart = vi.fn();
const onSaved = vi.fn();
const onProblem = vi.fn();

function steps(job: Partial<Job> = {}) {
  return <JobSteps job={{ ...JOB, ...job }} onStart={onStart} onSaved={onSaved} onProblem={onProblem} />;
}

function answer(status: number, data?: unknown, message = "") {
  const error = data ? undefined : { error: { code: "x", message } };
  POST.mockResolvedValueOnce({ data, error, response: new Response(null, { status }) } as never);
}

const button = (name: string) => screen.getByRole("button", { name });
const tap = (name: string) => act(async () => void fireEvent.click(button(name)));

beforeEach(() => {
  for (const mock of [POST, onStart, onSaved, onProblem]) mock.mockReset();
});
afterEach(() => vi.useRealTimers());

test("draws only the steps the server allows", () => {
  const { rerender } = render(steps({ steps: ["started", "done"] }));
  const buttons = screen.getAllByRole("button");
  expect(buttons.map((one) => one.textContent)).toEqual(["Started", "Done"]);
  for (const one of buttons) expect(one).toHaveClass("min-h-11"); // 44px (UX-DR31)
  rerender(steps({ steps: [] }));
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
});

test("each button names its Customer for a screen reader", () => {
  const { rerender } = render(steps());
  expect(button("Started for Asha")).toHaveTextContent(/^Started$/);
  rerender(steps({ customer_name: null }));
  expect(button("Started for customer")).toBeInTheDocument();
});

test("each step keeps its own column, so a double tap never lands on the next step", () => {
  const column = (name: string) => button(name).className.match(/col-start-\d/)?.[0];
  const { rerender } = render(steps());
  expect(["On the way for Asha", "Started for Asha", "Done for Asha"].map(column)).toEqual([
    "col-start-1",
    "col-start-2",
    "col-start-3",
  ]);
  rerender(steps({ steps: ["started", "done"] }));
  expect(column("Started for Asha")).toBe("col-start-2");
  rerender(steps({ steps: ["done"] }));
  expect(column("Done for Asha")).toBe("col-start-3");
});

test("On the way sends one request at once, with no dialog", async () => {
  render(steps());
  answer(200, SAVED);
  await tap("On the way for Asha");
  expect(POST).toHaveBeenCalledExactlyOnceWith(
    "/api/v1/jobs/{booking_id}/steps",
    expect.objectContaining({ params: { path: { booking_id: "b-1" } }, body: { step: "on_the_way" } }),
  );
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(onStart).toHaveBeenCalledOnce();
  expect(onSaved).toHaveBeenCalledExactlyOnceWith(SAVED);
  expect(onProblem).not.toHaveBeenCalled();
});

test("a double tap sends one request", async () => {
  render(steps());
  POST.mockReturnValueOnce(new Promise(() => {}) as never);
  await tap("Started for Asha");
  await tap("Started for Asha");
  expect(POST).toHaveBeenCalledOnce();
  expect(button("Started for Asha")).toHaveAttribute("aria-disabled", "true");
});

test("Done asks first; No sends nothing", async () => {
  render(steps());
  await tap("Done for Asha");
  const dialog = screen.getByRole("alertdialog", { name: "Mark this job as done?" });
  expect(dialog).toHaveTextContent("This cannot be undone.");
  await tap("No");
  expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  expect(POST).not.toHaveBeenCalled();
});

test("Yes marks the job as done", async () => {
  render(steps());
  const done = { ...SAVED, state: "completed", steps: [] };
  answer(200, done);
  await tap("Done for Asha");
  await tap("Yes");
  expect(POST.mock.calls[0][1]).toMatchObject({ body: { step: "done" } });
  expect(onSaved).toHaveBeenCalledExactlyOnceWith(done);
});

test.each([
  [409, "This booking was cancelled."],
  [404, "We could not find that."],
])("a %i gives the server's message and asks for a reload", async (status, message) => {
  render(steps());
  answer(status, undefined, message);
  await tap("Started for Asha");
  expect(onProblem).toHaveBeenCalledExactlyOnceWith(message, true);
});

test("a 500 or a network failure can be tried again", async () => {
  render(steps());
  answer(500, undefined, "Something went wrong.");
  await tap("Started for Asha");
  POST.mockRejectedValueOnce(new Error("network down"));
  await tap("Started for Asha");
  expect(onProblem.mock.calls).toEqual([
    [FAILED, false],
    [FAILED, false],
  ]);
  answer(200, SAVED);
  await tap("Started for Asha");
  expect(onSaved).toHaveBeenCalledOnce();
});

test("a request with no answer stops after 10 seconds, and the buttons work again", async () => {
  vi.useFakeTimers();
  render(steps());
  POST.mockImplementationOnce(((_path: string, options: { signal: AbortSignal }) =>
    new Promise((_resolve, reject) => {
      options.signal.addEventListener("abort", () => reject(new Error("aborted")));
    })) as never);
  await tap("Started for Asha");
  await act(() => vi.advanceTimersByTimeAsync(9_999));
  expect(onProblem).not.toHaveBeenCalled();
  await act(() => vi.advanceTimersByTimeAsync(1));
  expect(onProblem).toHaveBeenCalledExactlyOnceWith(FAILED, false);
  expect(button("Started for Asha")).not.toHaveAttribute("aria-disabled");
});

test("a 401 shows no message: the browser is on its way to log-in", async () => {
  render(steps());
  answer(401);
  await tap("Started for Asha");
  expect(onProblem).not.toHaveBeenCalled();
  expect(onSaved).not.toHaveBeenCalled();
});

test("when the dialog closes and the job stays, the focus goes back to Done", async () => {
  render(steps());
  await tap("Done for Asha");
  await tap("No");
  await waitFor(() => expect(button("Done for Asha")).toHaveFocus());

  answer(500);
  await tap("Done for Asha");
  await tap("Yes");
  await waitFor(() => expect(button("Done for Asha")).toHaveFocus());
});

test("draws exactly the server's list, even a strange one", () => {
  render(steps({ steps: ["on_the_way", "done"] }));
  const buttons = screen.getAllByRole("button");
  expect(buttons.map((one) => one.textContent)).toEqual(["On the way", "Done"]);
});
