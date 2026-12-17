// Tests for Reveal: a landing section fades in once, the first time it scrolls into view.
// It must never leave a section hidden: no JavaScript support, reduced motion, or already in view.
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { Reveal } from "./Reveal";

// A fake IntersectionObserver: the test decides when the section "scrolls into view".
let fire: (visible: boolean) => void = () => {};
const disconnect = vi.fn();
class FakeObserver {
  constructor(callback: (entries: { isIntersecting: boolean }[]) => void) {
    fire = (visible) => callback([{ isIntersecting: visible }]);
  }
  observe() {}
  disconnect = disconnect;
}

function setMotion({ reduce }: { reduce: boolean }) {
  window.matchMedia = vi.fn().mockReturnValue({ matches: reduce }) as never;
}

function renderAt(top: number) {
  // jsdom has no layout: pretend where the section sits on the page.
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ top } as DOMRect);
  render(
    <Reveal>
      <p>Section</p>
    </Reveal>,
  );
  return screen.getByText("Section").parentElement!;
}

beforeEach(() => {
  disconnect.mockReset();
  vi.stubGlobal("IntersectionObserver", FakeObserver);
  vi.stubGlobal("innerHeight", 800);
  setMotion({ reduce: false });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

test("a section below the fold waits, then shows once when it scrolls in", () => {
  const box = renderAt(2000);
  expect(box).toHaveAttribute("data-reveal", "waiting");
  act(() => fire(true));
  expect(box).toHaveAttribute("data-reveal", "shown");
  expect(disconnect).toHaveBeenCalled();
  act(() => fire(false)); // scrolling away never hides it again
  expect(box).toHaveAttribute("data-reveal", "shown");
});

test("a section already in view is not hidden", () => {
  const box = renderAt(100);
  expect(box).not.toHaveAttribute("data-reveal");
});

test("reduced motion never hides a section", () => {
  setMotion({ reduce: true });
  const box = renderAt(2000);
  expect(box).not.toHaveAttribute("data-reveal");
});

test("no IntersectionObserver never hides a section", () => {
  vi.stubGlobal("IntersectionObserver", undefined);
  const box = renderAt(2000);
  expect(box).not.toHaveAttribute("data-reveal");
});

test("no matchMedia never hides a section", () => {
  window.matchMedia = undefined as never;
  const box = renderAt(2000);
  expect(box).not.toHaveAttribute("data-reveal");
});
