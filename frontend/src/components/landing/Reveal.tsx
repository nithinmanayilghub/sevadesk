"use client";
// Reveal: a landing section fades and rises in once, the first time it scrolls into view
// (Story 8.3; the "Scroll reveal" recipe in .claude/skills/animate/RECIPES.md).
//
// It never leaves a section hidden by mistake:
// - The server HTML has no data-reveal, so with no JavaScript every section just shows.
// - It hides only sections BELOW the fold. A section already on screen does not move.
// - No IntersectionObserver or matchMedia (old browsers, tests), or reduced motion: no hiding.
// The look of "waiting" and "shown" lives in landing.css.
import { useEffect, useRef, useState, type ReactNode } from "react";

type State = "waiting" | "shown" | undefined;

export function Reveal({ children }: { children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null);
  const [state, setState] = useState<State>(undefined);

  useEffect(() => {
    const element = box.current;
    if (!element) return;
    if (typeof window.matchMedia !== "function" || typeof IntersectionObserver === "undefined") return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    if (element.getBoundingClientRect().top < window.innerHeight) return; // already on screen

    setState("waiting");
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setState("shown");
          observer.disconnect(); // once per page load: never animate again
        }
      },
      { rootMargin: "0px 0px -10% 0px" }, // start when the section is a little way in
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={box} data-reveal={state}>
      {children}
    </div>
  );
}
