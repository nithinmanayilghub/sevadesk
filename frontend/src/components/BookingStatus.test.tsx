// Tests for BookingStatus (story 5.4, UX-DR6): a Booking's state as a pill with a label AND
// an icon, so the meaning never depends on color alone.
import { render, screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { BookingStatus } from "./BookingStatus";

test.each([
  ["confirmed", "Confirmed"],
  ["requested", "Requested"],
  ["completed", "Completed"],
  ["cancelled", "Cancelled"],
  ["declined", "Declined"],
  ["expired", "Expired"],
] as const)("state %s shows the label %s with a hidden icon", (state, label) => {
  const { container } = render(<BookingStatus state={state} />);
  expect(screen.getByText(label)).toBeInTheDocument();
  expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

test("the pill never stretches in a flex column (the detail sheet)", () => {
  // Regression (manual check at 360px): in the sheet's flex column the badge filled the width.
  render(<BookingStatus state="confirmed" />);
  expect(screen.getByText("Confirmed")).toHaveClass("self-start");
});

test("confirmed is emerald and cancelled is zinc (UX-DR6)", () => {
  render(
    <>
      <BookingStatus state="confirmed" />
      <BookingStatus state="cancelled" />
    </>,
  );
  expect(screen.getByText("Confirmed")).toHaveClass("text-brand");
  expect(screen.getByText("Cancelled")).toHaveClass("text-muted-foreground");
});

test("completed is a green outline, so a done job does not look like a coming one", () => {
  render(
    <>
      <BookingStatus state="confirmed" />
      <BookingStatus state="completed" />
    </>,
  );
  expect(screen.getByText("Confirmed")).toHaveClass("bg-brand-soft"); // filled green
  const completed = screen.getByText("Completed");
  expect(completed).toHaveClass("text-brand", "border", "border-brand", "bg-transparent"); // outline
  expect(completed).not.toHaveClass("bg-brand-soft");
});

// Story 9.3: while a job is confirmed, its progress says more than "Confirmed".
test.each([
  ["confirmed", "not_started", "Confirmed"],
  ["confirmed", "on_the_way", "On the way"],
  ["confirmed", "started", "Started"],
  ["completed", "started", "Completed"], // the state wins once the job is over
  ["cancelled", "on_the_way", "Cancelled"],
] as const)("state %s with progress %s shows %s with a hidden icon", (state, progress, label) => {
  const { container } = render(<BookingStatus state={state} progress={progress} />);
  expect(container).toHaveTextContent(new RegExp(`^${label}$`));
  expect(container.querySelector("svg")).toHaveAttribute("aria-hidden", "true");
});

test("a job on the way keeps the green of a confirmed job", () => {
  render(<BookingStatus state="confirmed" progress="on_the_way" />);
  expect(screen.getByText("On the way")).toHaveClass("bg-brand-soft", "text-brand");
});
