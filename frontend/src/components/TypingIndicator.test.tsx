// Tests for TypingIndicator (story 6.1, UX-DR22): three dots after 1 s, "Still working…" after 10 s.
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { TypingIndicator } from "./TypingIndicator";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function advance(ms: number) {
  act(() => {
    vi.advanceTimersByTime(ms);
  });
}

const typing = () => screen.queryByRole("status", { name: "SevaDesk assistant is typing" });

test("shows nothing for the first second", () => {
  render(<TypingIndicator pending />);
  advance(999);
  expect(typing()).toBeNull();
});

test("shows the dots after 1 s, labelled as the assistant", () => {
  render(<TypingIndicator pending />);
  advance(1000);
  expect(typing()).not.toBeNull();
  expect(screen.getByText("SevaDesk assistant")).toBeTruthy();
  expect(screen.queryByText("Still working…")).toBeNull();
});

test('says "Still working…" after 10 s', () => {
  render(<TypingIndicator pending />);
  advance(10000);
  expect(screen.getByText("Still working…")).toBeTruthy();
});

test("goes away when the reply arrives, and starts again from 0 next time", () => {
  const { rerender } = render(<TypingIndicator pending />);
  advance(10000);
  rerender(<TypingIndicator pending={false} />);
  expect(typing()).toBeNull();
  rerender(<TypingIndicator pending />);
  advance(999);
  expect(typing()).toBeNull(); // the 1 s wait starts over
});
