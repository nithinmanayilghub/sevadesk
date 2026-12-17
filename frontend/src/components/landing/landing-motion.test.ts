// @vitest-environment node
// Tests for the landing page motion rules (Story 8.3, UX-DR34). jsdom cannot play animations, so
// these read the CSS and the source files as text.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { expect, test } from "vitest";

const SRC = join(__dirname, "..", "..");
// Comments are removed first, so a comment can never pass or fail a rule.
const css = readFileSync(join(__dirname, "landing.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

test("the landing curve is the strong ease-out", () => {
  expect(css).toContain("--ease-strong: cubic-bezier(0.23, 1, 0.32, 1)");
});

test("reduced motion turns off the hero entrance, the reveal and the press", () => {
  const reduced = css.slice(css.indexOf("@media (prefers-reduced-motion: reduce)"));
  expect(reduced).toContain(".landing-rise");
  expect(reduced).toContain("animation: none");
  expect(reduced).toContain("[data-reveal]");
  expect(reduced).toContain(".landing-pill:active");
});

test("no landing motion uses ease-in or scale(0)", () => {
  expect(css).not.toMatch(/ease-in[^-]|scale\(0\)/);
});

test("the press shrinks the pill a little, quickly", () => {
  expect(css).toMatch(/\.landing-pill:active\s*\{[^}]*scale:\s*0\.97/);
  expect(css).toMatch(/\.landing-pill\s*\{[^}]*150ms/);
});

function tsxFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return tsxFiles(path);
    return path.endsWith(".tsx") ? [path] : [];
  });
}

test("app screens and the Chat Page never use the landing motion", () => {
  const outside = tsxFiles(SRC).filter((path) => {
    const rel = relative(SRC, path).replaceAll("\\", "/");
    return !rel.startsWith("components/landing/") && rel !== "app/page.tsx";
  });
  expect(outside.length).toBeGreaterThan(10);
  for (const path of outside) {
    const text = readFileSync(path, "utf8");
    expect(text, path).not.toMatch(/landing-rise|landing-pill|<Reveal|landing\.css/);
  }
});
