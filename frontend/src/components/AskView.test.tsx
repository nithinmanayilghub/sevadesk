// Tests for AskView (Stories 10.1 and 10.2, FR-35 to FR-37): the Owner asks a question, reads the
// answer, opens a saved one, and asks it again.
// The API is mocked. Every word and number of an answer comes from the backend.
import { act, fireEvent, render as renderNow, screen, within } from "@testing-library/react";
import { beforeEach, expect, test, vi } from "vitest";
import { api } from "@/api/client";
import type { components } from "@/api/schema";
import { AskView } from "./AskView";

vi.mock("@/api/client", () => ({ api: { GET: vi.fn(), POST: vi.fn() } }));
const GET = vi.mocked(api.GET);
const POST = vi.mocked(api.POST);

type Answer = components["schemas"]["AnswerOut"];

const ANSWER: Answer = {
  answered: true,
  language: "en",
  text: "Finished jobs: 3. Value of finished jobs: ₹1,497.",
  counted: "Finished jobs · by Technician",
  parts: [
    {
      period: "Last week (23 Nov 2026 – 29 Nov 2026)",
      text: "Finished jobs: 3. Value of finished jobs: ₹1,497.",
      lines: [
        { label: "ravi@example.com", text: "2 · ₹998" },
        { label: "No Technician", text: "1 · ₹499" },
      ],
    },
  ],
  note: "The final amount can differ.",
};
const NO_AI = "We can't answer questions right now. Please try again later.";
const EXAMPLE = "How many jobs did we finish this week?";
const HINDI_EXAMPLE = "इस हफ़्ते कितने काम पूरे हुए?";

const LIST_PATH = "/api/v1/assistant/saved-answers";
const OPEN_PATH = "/api/v1/assistant/saved-answers/{saved_answer_id}";
const AGAIN_PATH = "/api/v1/assistant/saved-answers/{saved_answer_id}/ask-again";
const LINE = {
  saved_answer_id: "a",
  asked_at: "2020-11-30T05:12:00Z",
  language: "en",
  about: "Finished jobs · Last week",
  result: "Finished jobs: 3.",
};
const OPENED = {
  saved_answer_id: "a",
  asked_at: "2020-11-30T05:12:00Z",
  question: "Old question",
  answer: ANSWER,
  timezone: "Asia/Kolkata",
};
const gone = { error: { error: { code: "not_found", message: "Not found." } }, response: { status: 404 } };

// What the two GETs answer. Each test sets its own.
let lines: unknown[] = [];
let opened: unknown;

beforeEach(() => {
  POST.mockReset();
  GET.mockReset();
  lines = [];
  opened = { data: OPENED, response: { status: 200 } };
  GET.mockImplementation(((path: string) =>
    path === LIST_PATH
      ? Promise.resolve({ data: { answers: lines, timezone: "Asia/Kolkata" }, response: { status: 200 } })
      : Promise.resolve(opened)) as never);
});

/** Render, and wait for the list of saved answers. */
async function render(view: React.ReactElement) {
  await act(async () => {
    renderNow(view);
  });
}

const listLoads = () => (GET.mock.calls as unknown[][]).filter(([path]) => path === LIST_PATH).length;
const card = () => within(screen.getByRole("region", { name: "Answer" }));

async function tap(name: string | RegExp) {
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name }));
  });
}

function answerOnce(answer: unknown) {
  POST.mockImplementationOnce((() => Promise.resolve(answer)) as never);
}

const box = () => screen.getByRole("textbox", { name: "Your question" });

async function ask(question: string) {
  fireEvent.change(box(), { target: { value: question } });
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  });
}

test("the first view shows six examples, in English and Hindi", async () => {
  await render(<AskView />);
  expect(within(screen.getByRole("list", { name: "Example questions" })).getAllByRole("button")).toHaveLength(6);
  expect(screen.getByRole("button", { name: HINDI_EXAMPLE })).toHaveAttribute("lang", "hi");
});

test("an example fills the box and does not send", async () => {
  await render(<AskView />);
  fireEvent.click(screen.getByRole("button", { name: EXAMPLE }));
  expect(box()).toHaveValue(EXAMPLE);
  expect(box()).toHaveFocus();
  expect(POST).not.toHaveBeenCalled();
});

test("shows the answer with what it counted, the period, the lines and the note", async () => {
  answerOnce({ data: ANSWER });
  await render(<AskView />);
  await ask("Who did the most jobs last week?");

  expect(POST).toHaveBeenCalledWith("/api/v1/assistant/questions", {
    body: { question: "Who did the most jobs last week?" },
  });
  // One period: its numbers are the main sentence, so they show once.
  expect(card().getAllByText(ANSWER.text)).toHaveLength(1);
  for (const text of [
    "Who did the most jobs last week?",
    "Finished jobs · by Technician",
    "Last week (23 Nov 2026 – 29 Nov 2026)",
    "ravi@example.com",
    "2 · ₹998",
    "No Technician",
    "The final amount can differ.",
  ]) {
    expect(card().getByText(text)).toBeInTheDocument();
  }
});

test("the answer keeps the asked question when the box changes", async () => {
  answerOnce({ data: ANSWER });
  await render(<AskView />);
  await ask("First question");
  fireEvent.change(box(), { target: { value: "Second question" } });
  expect(within(screen.getByRole("region", { name: "Answer" })).getByText("First question")).toBeInTheDocument();
});

test("a comparison shows the difference and each period's own numbers", async () => {
  const part = (period: string, count: number) => ({ period, text: `Finished jobs: ${count}.`, lines: [] });
  answerOnce({
    data: { ...ANSWER, text: "Difference: +2.", parts: [part("This week", 3), part("Last week", 1)] },
  });
  await render(<AskView />);
  await ask("Compare this week with last week");
  for (const text of ["Difference: +2.", "This week", "Finished jobs: 3.", "Last week", "Finished jobs: 1."]) {
    expect(screen.getByText(text)).toBeInTheDocument();
  }
});

test("an error keeps the typed question and shows the server's message", async () => {
  answerOnce({ error: { error: { code: "too_many_requests", message: "Too many questions." } } });
  await render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByRole("alert")).toHaveTextContent("Too many questions.");
  expect(box()).toHaveValue("How many jobs?");
});

test("a bad question shows the message of the field, not the general one", async () => {
  const fields = [{ field: "question", message: "Write a question first." }];
  answerOnce({ error: { error: { code: "validation_error", message: "Some fields need fixing.", fields } } });
  await render(<AskView />);
  await ask("");
  expect(screen.getByRole("alert")).toHaveTextContent("Write a question first.");
});

test("a network failure shows the fixed message", async () => {
  POST.mockImplementationOnce((() => Promise.reject(new Error("offline"))) as never);
  await render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByRole("alert")).toHaveTextContent(NO_AI);
  expect(box()).toHaveValue("How many jobs?");
});

test("a second tap while waiting sends nothing", async () => {
  let finish!: (value: unknown) => void;
  POST.mockImplementationOnce((() => new Promise((resolve) => (finish = resolve))) as never);
  await render(<AskView />);
  await ask("How many jobs?");
  expect(screen.getByText("Working it out…")).toBeInTheDocument();
  await act(async () => {
    fireEvent.click(screen.getByRole("button", { name: "Ask" }));
  });
  expect(POST).toHaveBeenCalledTimes(1);

  await act(async () => finish({ data: ANSWER }));
  expect(screen.queryByText("Working it out…")).not.toBeInTheDocument();
  expect(screen.getByText("Finished jobs · by Technician")).toBeInTheDocument();
});

test("cannot answer shows examples in the answer's language", async () => {
  const text = "इस सवाल का जवाब नहीं मिल सकता। इनमें से कोई पूछें:";
  answerOnce({ data: { answered: false, language: "hi", text, counted: null, parts: [], note: null } });
  await render(<AskView />);
  await ask("कल मौसम कैसा होगा?");
  expect(screen.getByText(text)).toBeInTheDocument();
  expect(screen.getByRole("button", { name: HINDI_EXAMPLE })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: EXAMPLE })).not.toBeInTheDocument();
});

test("the AI's words are the main sentence, and the numbers stay below them", async () => {
  answerOnce({ data: { ...ANSWER, words: "You finished 3 jobs." } });
  await render(<AskView />);
  await ask("How many jobs?");
  expect(card().getByText("You finished 3 jobs.")).toBeInTheDocument();
  expect(card().getAllByText(ANSWER.text)).toHaveLength(1);
});

test("a comparison with words still shows the difference", async () => {
  const part = (period: string, count: number) => ({ period, text: `Finished jobs: ${count}.`, lines: [] });
  const parts = [part("This week", 3), part("Last week", 1)];
  answerOnce({ data: { ...ANSWER, words: "You did 2 more.", text: "Difference: +2.", parts } });
  await render(<AskView />);
  await ask("Compare this week with last week");
  for (const text of ["You did 2 more.", "Difference: +2.", "Finished jobs: 3.", "Finished jobs: 1."]) {
    expect(card().getByText(text)).toBeInTheDocument();
  }
});

test("with saved answers the page shows the list, not the examples", async () => {
  lines = [LINE];
  await render(<AskView />);
  expect(screen.getByRole("heading", { name: "Saved answers" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: EXAMPLE })).not.toBeInTheDocument();
});

test("a new answer loads the list again", async () => {
  answerOnce({ data: ANSWER });
  await render(<AskView />);
  lines = [LINE];
  await ask("How many jobs?");
  expect(listLoads()).toBe(2);
  expect(screen.getByRole("button", { name: /Last week/ })).toBeInTheDocument();
  // The fresh answer is not an opened one.
  expect(screen.queryByRole("button", { name: "Ask again" })).not.toBeInTheDocument();
});

test("a tap opens a saved answer with its time, and moves the focus to it", async () => {
  lines = [LINE];
  await render(<AskView />);
  await tap(/Last week/);
  expect(GET).toHaveBeenLastCalledWith(OPEN_PATH, { params: { path: { saved_answer_id: "a" } } });
  expect(card().getByText("Old question")).toBeInTheDocument();
  expect(card().getByText("Asked Mon, 30 Nov 2020, 10:42 am")).toBeInTheDocument();
  expect(card().getByRole("button", { name: "Ask again" })).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Answer" })).toHaveFocus();
});

test("Ask again shows the new answer and loads the list again", async () => {
  lines = [LINE];
  await render(<AskView />);
  await tap(/Last week/);
  const text = "Finished jobs: 5.";
  const answer = { ...ANSWER, text, parts: [{ ...ANSWER.parts[0], text }] };
  answerOnce({ data: { ...OPENED, saved_answer_id: "b", asked_at: "2020-12-07T05:12:00Z", answer } });
  await tap("Ask again");
  expect(POST).toHaveBeenCalledWith(AGAIN_PATH, { params: { path: { saved_answer_id: "a" } } });
  expect(card().getByText(text)).toBeInTheDocument();
  expect(card().getByText("Asked Mon, 7 Dec 2020, 10:42 am")).toBeInTheDocument();
  expect(screen.getByRole("region", { name: "Answer" })).toHaveFocus();
  expect(listLoads()).toBe(2);
});

test("an answer that is gone says so, and the list loads again", async () => {
  lines = [LINE];
  opened = gone;
  await render(<AskView />);
  lines = [];
  await tap(/Last week/);
  expect(screen.getByRole("alert")).toHaveTextContent("This answer is no longer saved.");
  expect(screen.queryByRole("button", { name: /Last week/ })).not.toBeInTheDocument();
  expect(box()).not.toHaveAttribute("aria-invalid");
});

test.each([
  ["a limit", () => Promise.resolve({ error: { error: { message: "Too many questions." } }, response: { status: 429 } }), "Too many questions."],
  ["no network", () => Promise.reject(new Error("offline")), NO_AI],
])("Ask again with %s keeps the opened answer", async (_, reply, message) => {
  lines = [LINE];
  await render(<AskView />);
  await tap(/Last week/);
  POST.mockImplementationOnce(reply as never);
  await tap("Ask again");
  expect(screen.getByRole("alert")).toHaveTextContent(message);
  expect(card().getByText("Old question")).toBeInTheDocument();
  // The question box is not the problem.
  expect(box()).not.toHaveAttribute("aria-invalid");
});

test("taps while a question runs send nothing", async () => {
  lines = [LINE];
  await render(<AskView />);
  await tap(/Last week/);
  let finish!: (value: unknown) => void;
  POST.mockImplementationOnce((() => new Promise((resolve) => (finish = resolve))) as never);
  await tap("Ask again");
  const loads = GET.mock.calls.length;
  await tap("Ask again");
  await tap(/Last week/);
  await tap("Ask");
  expect(POST).toHaveBeenCalledTimes(1);
  expect(GET).toHaveBeenCalledTimes(loads);
  await act(async () => finish({ data: OPENED }));
});
