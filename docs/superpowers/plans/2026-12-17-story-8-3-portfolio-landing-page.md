# Story 8.3 — Portfolio landing page — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the existing landing page, and add: a clearer hero picture, the demo + GitHub links, a "How it's built" strip, and calm entry and press motion.

**Architecture:** The landing page stays a server component. Two tiny client islands are added: `DemoLinks` (asks the backend whether the demo is on, and for the demo chat slug) and `Reveal` (fades a section in once when it first scrolls into view). The hero entrance and the press feedback are pure CSS. The backend `GET /api/v1/demo` also returns the demo Business's chat slug, because the slug changes on every demo reset (Story 8.2). The CI size check (`chat-page-size.mjs`) measures the landing page too.

**Tech Stack:** FastAPI + SQLAlchemy (pytest in WSL), Next.js 16 + Tailwind v4 + vitest (Windows), `next/image`.

**Spec:** `_bmad-output/planning-artifacts/epics.md` → "Story 8.3: Portfolio landing page" (rewritten 2026-12-17). Issue #42. Design: `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/DESIGN.md` → "Redesign (2026-12-08)". Motion rules: `.claude/skills/animate/SKILL.md`, `.claude/skills/choreograph/SKILL.md`, `.claude/skills/animate/RECIPES.md` ("Scroll reveal").

## Global Constraints

- Do NOT change any existing section, photo, copy, colour, font or nav link, except the two hero photos (`electricians.jpg`, `tool-rack.jpg`).
- Don Norman: conceptual model (hero = customer messages → technician at home), signifiers (every action is a pill or has an arrow), feedback (press state on every pill; an error message when Demo log-in fails), mapping (link text says where it goes), constraints (a demo control shows only when it can work: `enabled && chatSlug`).
- Motion: only `opacity` and `transform`/`scale`; never `scale(0)`; never `ease-in`. One NEW curve token, `--ease-strong: cubic-bezier(0.23, 1, 0.32, 1)`, added in `@theme` (class `ease-strong`). Do NOT override Tailwind's built-in `--ease-out` (app screens use it).
- Hero entrance: headline 0 ms / 600 ms / 12 px rise; subtext + "Start free" row 100 ms / 500 ms / 8 px; picture group 180 ms / 500 ms / 6 px. Played once, on load. The nav does not move.
- Scroll reveal: below-the-hero sections only, 600 ms, 16 px rise, once per page load, never again.
- Press: pills scale to `0.97` on `:active`, 150 ms, `ease-strong`. Tailwind v4 `active:scale-*` sets the CSS `scale` property, so the transition list must name `scale`.
- No new hover motion. Existing hovers change colour only.
- `prefers-reduced-motion: reduce`: no movement, no stagger, no scale. Content appears at once.
- Landing page total under 1 MB on mobile (1 048 576 bytes, photos included). Chat Page stays ≤ 200 KB (204 800 bytes). Landing CSS goes into the shared stylesheet, so keep it small: record the Chat Page total before Task 5 and after it.
- No landing motion class (`landing-rise`, `Reveal`) on app screens (`/app/...`) or the Chat Page (`/c/...`).
- Photos: Unsplash License only (not "Unsplash+"), each used once, alt text says what it shows, stored in `frontend/public/images/landing/`. Next 16 allows only quality 75 (no `images.qualities` in `next.config.ts`), so shrink the source file, not the quality.
- GitHub link: `https://github.com/nithinmanayilghub/sevadesk`, `target="_blank"`, `rel="noopener noreferrer"`, sr-only text "(opens in a new tab)".
- Global lookups only inside an allow-listed `system_scope` (AR-6). New caller name: `"demo_status"`.

## Review Focus

1. Demo on, but not seeded yet → `GET /api/v1/demo` answers `{enabled: true, chat_slug: null}`; the landing page shows NO demo control (Demo log-in would answer 401). (Tasks 1, 3)
2. Backend down or `/api/v1/demo` errors → landing page renders fully; demo controls hidden; GitHub link still shows. (Tasks 2, 3)
3. "Demo log-in" fails (429, 401) or the network throws → the button is enabled again and the backend's message shows with `role="alert"`. (Task 3)
4. JavaScript slow, or no `IntersectionObserver`/`matchMedia` → no section stays invisible. (Task 5)
5. Reduced motion on → `Reveal` never hides anything, and the CSS turns off the hero keyframes. (Task 5)

## Known limits (accepted)

- `system_scope("demo_status")` writes one audit log line per landing-page and login-page view, on demo sites only (off sites never look). Accepted: demo traffic is small and holds only fake data. A code comment says so. A cached slug saved by `reset_demo` is the later fix if the log gets noisy.

## Learning tags

| File | Tag |
|---|---|
| `backend/app/modules/demo/router.py`, `backend/app/core/tenancy.py` | CORE (multi-tenancy: a global lookup, then a tenant scope) |
| `backend/app/modules/business/service.py`, `backend/tests/integration/test_tenant_isolation.py` | STANDARD |
| `frontend/src/lib/useDemoStatus.ts`, `frontend/src/components/landing/DemoLinks.tsx` | STANDARD |
| `frontend/src/components/landing/Reveal.tsx`, `LandingPage.tsx`, `globals.css` | STANDARD |
| `frontend/scripts/chat-page-size.mjs` | STANDARD |
| `frontend/openapi.json`, `frontend/src/api/schema.d.ts`, photos | BOILERPLATE |

Checkpoint for the user after Task 1 (the only CORE task).

---

### Task 0: Start

- [ ] Set `8-3-portfolio-landing-page: in-progress` in `_bmad-output/implementation-artifacts/sprint-status.yaml`. Commit with the story text update in `epics.md`: `docs: Story 8.3 story text; in progress (#42)`.

---

### Task 1: `GET /api/v1/demo` also returns the demo chat slug (CORE)

**Files:**
- Modify: `backend/app/modules/demo/router.py` (`DemoStatus`, `demo_status`)
- Modify: `backend/app/core/tenancy.py:22-24` (add `"demo_status"` to `SYSTEM_SCOPE_CALLERS`)
- Modify: `backend/app/modules/business/service.py` (new `current_chat_slug`; `get_setup` at `:268` calls it)
- Modify: `backend/tests/integration/test_tenant_isolation.py:502` (reason text)
- Test: `backend/tests/integration/test_demo_login.py`
- Regenerate: `frontend/openapi.json`, `frontend/src/api/schema.d.ts`

**Interfaces:**
- Produces: `DemoStatus(enabled: bool, chat_slug: str | None)`; JSON `{"enabled": bool, "chat_slug": str | null}`.
- Produces: `business_service.current_chat_slug(session: Session) -> str` — the chat slug of the Business in the current tenant scope (`BusinessRepository(session).get_current().chat_slug`).

- [ ] **Step 1: Write the failing tests** (in `test_demo_login.py`; add imports `from app.modules import accounts` only if needed — use `from app.modules.accounts import service as accounts_service` and `from app.modules.demo.data import SEED_BUSINESSES`)

```python
def test_demo_status_gives_a_working_solo_chat_link(committed_demo, client, monkeypatch):
    # The slug changes on every reset, so the landing page asks for it at run time.
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    status = client.get("/api/v1/demo").json()
    assert status["enabled"] is True
    page = client.get(f"/api/v1/chat/{status['chat_slug']}")
    assert page.status_code == 200
    assert page.json()["business_name"] == SEED_BUSINESSES["solo"].name


def test_demo_status_before_seed_has_no_slug(migrated_db, client, monkeypatch):
    with Session(get_engine()) as session, session.begin():
        delete_demo(session)
    monkeypatch.setattr(get_settings(), "app_env", "demo")
    assert client.get("/api/v1/demo").json() == {"enabled": True, "chat_slug": None}


def test_demo_status_off_never_looks_up_the_demo(client, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("looked up the demo on a site with no demo")

    monkeypatch.setattr(get_settings(), "app_env", None)
    monkeypatch.setattr(accounts_service, "business_id_for_email", boom)
    assert client.get("/api/v1/demo").json() == {"enabled": False, "chat_slug": None}
```

Check the real Chat Page route path in `backend/app/modules/business/` (or `inbox`) router before writing the second request; use that path.
Change the existing `test_demo_status_says_when_the_button_shows`: add `migrated_db` and a `delete_demo` at the start (so no other test's seed leaks in), and assert `{"enabled": enabled, "chat_slug": None}`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `wsl --cd "/mnt/c/Books/DataSense Community/Seva Desk/backend" uv run pytest tests/integration/test_demo_login.py -v`
Expected: FAIL — `chat_slug` key missing.

- [ ] **Step 3: Implement**

- `business_service.current_chat_slug(session) -> str` ("inside a tenant scope"); `get_setup` uses it.
- `demo_status(session: SessionDep) -> DemoStatus`: if `not _demo_on()` → `DemoStatus(enabled=False, chat_slug=None)` with no DB call. Else inside `system_scope("demo_status")` call `accounts_service.business_id_for_email(session, SEED_BUSINESSES["solo"].owner_email)`; `None` → `chat_slug=None`; else inside `tenant_scope(business_id)` read `business_service.current_chat_slug(session)`. Comments: the global lookup is the audited exception (AR-6); the Business row is read only inside its own tenant; the audit-noise limit above.
- `"demo_status"` in `SYSTEM_SCOPE_CALLERS`, one-line comment.
- `test_tenant_isolation.py:502` reason → `"returns only the fixed demo Business's chat slug, already a public link; no session data"`.

- [ ] **Step 4: Run tests to verify they pass**

Run: Step 2 command, then `wsl --cd ".../backend" uv run pytest -m isolation -q`, then `uv run pytest tests/unit/test_ci_workflow.py -q`.
Expected: PASS.

- [ ] **Step 5: Regenerate the API types**

Run: `wsl --cd ".../backend" uv run python -m app.export_openapi ../frontend/openapi.json`, then PowerShell `cd frontend; npm run gen:api`.
Expected: `DemoStatus` in `schema.d.ts` has `chat_slug`.

- [ ] **Step 6: Commit** — `feat(demo): demo status also returns the solo chat slug (#42)`.

**CHECKPOINT** — stop; explain the flow: off → no lookup; on → audited global lookup → tenant scope → slug.

---

### Task 2: One "is the demo on?" hook for the login page and the landing page

**Files:**
- Create: `frontend/src/lib/useDemoStatus.ts`
- Test: `frontend/src/lib/useDemoStatus.test.ts`
- Modify: `frontend/src/components/LoginForm.tsx:34-43`

**Interfaces:**
- Produces: `useDemoStatus(): { enabled: boolean; chatSlug: string | null }`. Starts `{ enabled: false, chatSlug: null }`; maps `data?.chat_slug ?? null`; any error keeps the start value.

- [ ] **Step 1: Write the failing tests** (mock `@/api/client` like `LoginForm.test.tsx:8`; `renderHook`)

- `"starts off, then reports the backend's answer"`: GET → `{ data: { enabled: true, chat_slug: "demo-ac-x1" } }` → first `{enabled:false, chatSlug:null}`, then `{enabled:true, chatSlug:"demo-ac-x1"}`; GET called with `"/api/v1/demo"`.
- `"a missing slug becomes null"`: GET → `{ data: { enabled: true } }` → `{enabled:true, chatSlug:null}`.
- `"stays off when the request fails"`: GET rejects → stays off.

- [ ] **Step 2: Run** `cd frontend; npx vitest run src/lib/useDemoStatus.test.ts` → FAIL.
- [ ] **Step 3: Implement** the hook; in `LoginForm` replace the `demoOn` state + effect with `const { enabled: demoOn } = useDemoStatus();`.
- [ ] **Step 4: Run** `npx vitest run src/lib/useDemoStatus.test.ts src/components/LoginForm.test.tsx` → PASS (LoginForm tests unchanged).
- [ ] **Step 5: Commit** — `refactor(frontend): one useDemoStatus hook for the demo checks (#42)`.

---

### Task 3: "How it's built" strip with the demo and GitHub links

**Files:**
- Create: `frontend/src/components/landing/DemoLinks.tsx` (`"use client"`)
- Test: `frontend/src/components/landing/DemoLinks.test.tsx`
- Modify: `frontend/src/components/landing/LandingPage.tsx` (new `HowItsBuilt` between `YourTeam` and `Footer`; `GITHUB_URL`; Gestalt comment at top)
- Test: `frontend/src/components/landing/LandingPage.test.tsx`

**Interfaces:**
- Consumes: `useDemoStatus()` (Task 2); `landingPath(permissions)` from `@/lib/pages`; `api.POST("/api/v1/demo/login")`.
- Produces: `<DemoLinks />` (no props). `HowItsBuilt`: `id="built"`, `aria-labelledby="built-title"`.

Copy (exact):
- Eyebrow `How it's built`; h2 `Built like a real product.`
- Items: `Tests` — `Strict TDD. pytest and vitest run on every pull request.`; `Evals` — `AI replies are graded by evals before they can merge.`; `Tracing and AWS deploy` — `Every request is traced with OpenTelemetry. Built to deploy on AWS.`
- Controls: `Try the chat` (pill link, `/c/<slug>`), `Demo log-in` (pill button), `View the code on GitHub` (arrow link + sr-only `(opens in a new tab)`).
- General error: `Something went wrong. Please try again.`

Panel: `rounded-section bg-muted` (not `bg-card`: the Footer below is cream, and figure/ground needs a change). Update the top Gestalt comment.

- [ ] **Step 1: Write the failing `DemoLinks` tests** (mock `@/lib/useDemoStatus`, `@/api/client`, `next/navigation`)

- `"shows Try the chat with the demo slug"`: `{enabled:true, chatSlug:"demo-ac-x1"}` → link `Try the chat` `href="/c/demo-ac-x1"`, and button `Demo log-in`.
- `"hides both controls when the demo is not seeded"`: `{enabled:true, chatSlug:null}` → neither.
- `"shows nothing when the demo is off"`: `{enabled:false, chatSlug:null}` → neither.
- `"Demo log-in opens the app as the demo Owner"`: POST → `{ data: { permissions: [...] } }` → `replace(landingPath(permissions))`; button disabled while the request runs.
- `"a refused Demo log-in shows the backend's message"`: POST → `{ error: { error: { code: "too_many_attempts", message: "Too many tries." } } }` → `role="alert"` has `Too many tries.`; button enabled again; `replace` not called.
- `"a network failure shows the general message"`: POST rejects → alert `Something went wrong. Please try again.`; button enabled.

- [ ] **Step 2: Write the failing `LandingPage` tests** (mock `@/lib/useDemoStatus` → `{enabled:false, chatSlug:null}` and `next/navigation`)

- `"the How it's built strip names tests, evals and tracing"`: region `/built like a real product/i` contains `Tests`, `Evals`, `Tracing and AWS deploy`.
- `"the GitHub link opens the repo in a new tab"`: link `/view the code on github/i` → `href=GITHUB_URL`, `target="_blank"`, `rel` contains `noopener`, name contains `opens in a new tab`.
- `"the page shows no pricing plans"`: body text does not match `/pricing|per month|\/mo\b/i`.

- [ ] **Step 3: Run** `npx vitest run src/components/landing` → FAIL.
- [ ] **Step 4: Implement.** `DemoLinks` renders nothing unless `enabled && chatSlug`. Pills reuse the `StartFree` look (espresso pill + ember tile; icons `MessageCircle`, `LogIn`). Login handler: `try { send; data → router.replace(landingPath(data.permissions)); error → message } catch { general } finally { busy false }`, like `LoginForm.tsx:60-81`.
- [ ] **Step 5: Run** `npx vitest run src/components/landing` → PASS.
- [ ] **Step 6: Commit** — `feat(landing): How it's built strip with demo and GitHub links (#42)`.

---

### Task 4: Clearer hero picture

**Files:**
- Add: `frontend/public/images/landing/technician-at-home.jpg`
- Delete: `frontend/public/images/landing/electricians.jpg`, `tool-rack.jpg`
- Modify: `frontend/src/components/landing/LandingPage.tsx:165-187`
- Modify: `_bmad-output/planning-artifacts/ux-designs/ux-seva-desk-2026-11-01/DESIGN.md:138` (add: "the hero shows a technician at a customer's home, next to a small chat preview")
- Test: `frontend/src/components/landing/LandingPage.test.tsx`

**Photo choice (manual step):** search unsplash.com for "indian technician air conditioner home", "indian plumber kitchen", "indian electrician house". The person is clearly a technician; the setting is clearly inside a home; the licence says "Unsplash License". Download about 1280 px wide, under 250 KB. Open it with Read to check it. Write the alt text from what it really shows.

- [ ] **Step 1: Write the failing tests**

- `"the hero photo shows a technician at work in a home"`: in the hero region, `getByAltText(/technician.*home|home.*technician/i)`.
- `"the hero shows a small chat preview that ends in a booking"`: in the hero, `getByRole("figure", { name: /chat preview/i })` contains `AC not cooling`, `₹499`, `Booked`.
- `"the old hero photos are gone"`: no `img` `src` contains `electricians` or `tool-rack`.

- [ ] **Step 2: Run** `npx vitest run src/components/landing/LandingPage.test.tsx` → FAIL.
- [ ] **Step 3: Implement.** Tall `Photo` (`row-span-2 aspect-[3/4]`, `eager`) uses the new file. Replace the `tool-rack` `Photo` with `HeroChatPreview`: `figure` `aria-label="Chat preview"`, `bg-card`, no fixed aspect, `text-xs`, three short lines: `AC not cooling` (customer bubble), `₹499 · Today 4:30 pm` (reply bubble), green `Check` + `Booked`. No emoji. Comment: "Conceptual model (Don Norman): the hero shows the whole product in three lines." The `24/7` card stays. Delete the two old files.
- [ ] **Step 4: Run** `npx vitest run src/components/landing` → PASS.
- [ ] **Step 5: Commit** — `design(landing): hero shows a technician at home and a chat preview (#42)`.

---

### Task 5: Hero entrance, scroll reveal, press feedback

**Files:**
- Modify: `frontend/src/app/globals.css`
- Create: `frontend/src/components/landing/Reveal.tsx` (`"use client"`)
- Test: `frontend/src/components/landing/Reveal.test.tsx`
- Modify: `frontend/src/components/landing/LandingPage.tsx` (hero classes; wrap `HowItWorks`, `Trades`, `YourTeam`, `HowItsBuilt` in `<Reveal>`; press classes on `StartFree`)
- Modify: `frontend/src/components/landing/DemoLinks.tsx` (press classes)
- Test: `frontend/src/app/globals.motion.test.ts` (`// @vitest-environment node`)

**Before starting:** `npm run build; npm run check:chat-size` → write down the Chat Page total.

**Interfaces:**
- Produces: `<Reveal>{children}</Reveal>` — one `div` with `data-reveal` = absent | `"waiting"` | `"shown"`.
- Produces CSS: class `landing-rise` with defaults 600 ms / 12 px / 0 ms; variants `landing-rise-2` (100 ms delay, 500 ms, 8 px) and `landing-rise-3` (180 ms delay, 500 ms, 6 px) via custom properties inside globals.css (no arbitrary-property classes in TSX, to keep shared CSS small).

`Reveal` rules (exact):
1. If `typeof window.matchMedia !== "function"` or `typeof IntersectionObserver === "undefined"` → do nothing (pattern: `Composer.tsx:15`, `CalendarView.tsx:41`).
2. If `matchMedia("(prefers-reduced-motion: reduce)").matches` → do nothing.
3. Else if the element's top is below `window.innerHeight` → set `"waiting"` and observe (`rootMargin: "0px 0px -10% 0px"`).
4. First intersection → `"shown"`, disconnect. Never back to `"waiting"`.
5. Already in view at mount → no attribute.

CSS (exact values):
- `@theme { --ease-strong: cubic-bezier(0.23, 1, 0.32, 1); }` with a comment: strong ease-out for the landing page (animate skill); Tailwind's own `--ease-out` stays for the app.
- `@keyframes landing-rise { from { opacity: 0; transform: translateY(var(--rise-distance, 12px)); } }`
- `.landing-rise { animation: landing-rise var(--rise-duration, 600ms) var(--ease-strong) var(--rise-delay, 0ms) both; }`
- `.landing-rise-2 { --rise-delay: 100ms; --rise-duration: 500ms; --rise-distance: 8px; }` and `.landing-rise-3 { --rise-delay: 180ms; --rise-duration: 500ms; --rise-distance: 6px; }`
- `[data-reveal="waiting"] { opacity: 0; transform: translateY(16px); }`
- `[data-reveal="shown"] { transition: opacity 600ms var(--ease-strong), transform 600ms var(--ease-strong); }` (only on "shown": no visible fade-out when a section starts waiting)
- `@media (prefers-reduced-motion: reduce) { .landing-rise { animation: none; } [data-reveal] { transition: none; opacity: 1; transform: none; } }`
- Write no comment that contains the words `ease-in` or `scale(0)`.

Press classes on every landing pill: `transition-[color,background-color,scale] duration-150 ease-strong active:scale-[0.97] motion-reduce:active:scale-100`.

- [ ] **Step 1: Write the failing `Reveal` tests** (fake `IntersectionObserver` and `matchMedia` on `window`; stub `getBoundingClientRect().top`)

- `"a section below the fold waits, then shows once when it scrolls in"`: top 2000, innerHeight 800 → `"waiting"`; intersect → `"shown"`; `disconnect` called; intersect again → still `"shown"`.
- `"a section already in view is not hidden"`: top 100 → no `data-reveal`.
- `"reduced motion never hides a section"`: matches true, top 2000 → no `data-reveal`, no observer.
- `"no IntersectionObserver never hides a section"`: delete the fake, top 2000 → no `data-reveal`.

- [ ] **Step 2: Write the failing CSS tests** (`globals.motion.test.ts`; strip `/* … */` comments before matching)

- `"the landing curve is the strong ease-out"`: contains `--ease-strong: cubic-bezier(0.23, 1, 0.32, 1)`.
- `"Tailwind's own ease-out is not overridden"`: does not match `/--ease-out\s*:/`.
- `"reduced motion turns off the hero entrance and the reveal"`: the text after `@media (prefers-reduced-motion: reduce)` contains `.landing-rise`, `animation: none`, `[data-reveal]`.
- `"no landing motion uses ease-in or scale(0)"`: does not match `/ease-in[^-]|scale\(0\)/`.
- `"app screens and the Chat Page never use the landing motion"`: every `.tsx` under `src/` except `src/components/landing/**` and `src/app/page.tsx` contains neither `landing-rise` nor `<Reveal`.

- [ ] **Step 3: Write the failing hero tests** (in `LandingPage.test.tsx`)

- `"the hero headline, text and pictures enter one after another"`: h1 has `landing-rise`; the `Start free` row has `landing-rise landing-rise-2`; the picture group has `landing-rise landing-rise-3`; the nav has no `landing-rise`.
- `"the main pill shrinks a little when pressed"`: `Start free` link class contains `active:scale-[0.97]` and `transition-[color,background-color,scale]`.

- [ ] **Step 4: Run** `npx vitest run src/components/landing src/app/globals.motion.test.ts` → FAIL.
- [ ] **Step 5: Implement** with the exact values above.
- [ ] **Step 6: Run** `npx vitest run` → PASS; `npm run lint; npm run typecheck` → clean.
- [ ] **Step 7: Look at it** — `npm run build; npm run start`; open `/` at 360, 390 and 1440 px. Hero plays once; sections fade in once; pills shrink on press; the chat preview card fits at 360 px; with DevTools "prefers-reduced-motion: reduce" nothing moves. Run `npm run check:chat-size` and compare with the total from "Before starting". Run the `review-animations` skill on the diff; fix must-fix findings.
- [ ] **Step 8: Commit** — `feat(landing): hero entrance, scroll reveal and press feedback (#42)`.

---

### Task 6: CI size check covers the landing page (≤ 1 MB, photos included)

Keep the file name `chat-page-size.mjs`, the npm script `check:chat-size`, and the CI step text (`backend/tests/unit/test_ci_workflow.py:100-109` matches them exactly).

**Files:**
- Modify: `frontend/scripts/chat-page-size.mjs` (top comment: now checks two pages)
- Test: `frontend/scripts/chat-page-size.test.mjs`

**Interfaces:**
- Produces: `PAGES = [{ path: "/c/size-check", limit: 204_800, rule: "NFR-6" }, { path: "/", limit: 1_048_576, rule: "FR-31" }]` (replaces `PAGE_PATH` and `LIMIT_BYTES`; `waitForServer` uses `PAGES[0].path`).
- Produces: `measure(baseUrl, fetchFn, pagePath = "/c/size-check")`; `imagePaths(html): string[]`; `MOBILE_IMAGE_WIDTH = 828`.
- `imagePaths` rule: for each `<img>`, read `srcset` (decode `&amp;`); pick the smallest width `>= 828`; else the largest; no `srcset` → `src` (decode `&amp;` too). Own paths only.
- `assetPaths` skips `<link rel="preload" as="image">` (the image is counted once, by `imagePaths`, at the mobile width).
- Image fetches send `Accept: image/avif,image/webp,*/*` (Next sends WebP only when asked).

- [ ] **Step 1: Write the failing tests** (existing tests stay; `fakeFetch` looks up `pathname + search`)

- `"imagePaths picks the mobile-sized copy of each photo"`: `<img srcSet="/_next/image?url=a.jpg&amp;w=640&amp;q=75 640w, /_next/image?url=a.jpg&amp;w=828&amp;q=75 828w, /_next/image?url=a.jpg&amp;w=1200&amp;q=75 1200w" src="/_next/image?url=a.jpg&amp;w=1200&amp;q=75">` → `["/_next/image?url=a.jpg&w=828&q=75"]`.
- `"imagePaths falls back to src when there is no srcset"`: `<img src="/logo.png">` → `["/logo.png"]`.
- `"an image preload link is not counted twice"`: `<link rel="preload" as="image" href="/_next/image?url=a.jpg&amp;w=3840&amp;q=75">` → `assetPaths` returns `[]`.
- `"measure counts photos and asks for WebP"`: page with `<img src="/p.jpg">` on path `/` → rows include `/p.jpg`; the fake fetch saw `Accept` containing `image/webp` for it.

- [ ] **Step 2: Run** `npx vitest run scripts/chat-page-size.test.mjs` → FAIL.
- [ ] **Step 3: Implement**; `main()` loops `PAGES`, prints rows per page, sets `process.exitCode = 1` for any page over its limit: `<path> first load is <n> bytes: over the <limit> limit (<rule>).`
- [ ] **Step 4: Run** the tests → PASS; then `npm run build; npm run check:chat-size` → both totals under their limits; spot-check that one `/_next/image` answer is 200 with `content-type: image/webp`. Over 1 MB → shrink the new photo file.
- [ ] **Step 5: Commit** — `ci: size check also covers the landing page (#42)`.

---

### Task 7: Story done

- [ ] Full frontend suite (`npx vitest run`), lint, typecheck; touched backend tests + `-m isolation` + `tests/unit/test_ci_workflow.py` (WSL). All green.
- [ ] `docs/learning/architecture-map.md:125`: size-check row now covers the landing page (and the Chat Page total from Task 5); note `GET /api/v1/demo` returns `chat_slug`.
- [ ] `8-3-portfolio-landing-page: done` in `sprint-status.yaml` (on this branch; main is protected).
- [ ] Commit the Emil Kowalski skills (`.claude/skills/`, MIT licence file included): `chore: Emil Kowalski motion skills; Story 8.3 done (#42)`.
- [ ] Whole-branch review by an Opus subagent; then mattpocock code-review before the PR.
- [ ] Then `docs/agents/after-story.md` (Understanding Gate, hands-on task, learning notes).
