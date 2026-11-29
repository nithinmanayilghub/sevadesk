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
