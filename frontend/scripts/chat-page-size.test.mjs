// @vitest-environment node
// Tests for the Chat Page size check (NFR-6): which files count, and how they are summed.
import { expect, test } from "vitest";
import { assetPaths, gzipBytes, imagePaths, measure } from "./chat-page-size.mjs";

const HTML = `<!DOCTYPE html><html><head>
<link rel="stylesheet" href="/_next/static/css/app.css" data-precedence="next"/>
<link rel="preload" href="/_next/static/media/inter.woff2" as="font" type="font/woff2" crossorigin=""/>
<script src="/_next/static/chunks/main.js" async=""></script>
<script async="" src="/_next/static/chunks/page.js"></script>
<script src="/_next/static/chunks/main.js" async=""></script>
<script src="/_next/static/chunks/polyfills.js" noModule=""></script>
<script>self.__next_f.push([1,"inline"])</script>
<link rel="icon" href="/favicon.ico"/>
</head><body></body></html>`;

test("finds scripts, stylesheets and preloads", () => {
  expect(assetPaths(HTML).sort()).toEqual([
    "/_next/static/chunks/main.js",
    "/_next/static/chunks/page.js",
    "/_next/static/css/app.css",
    "/_next/static/media/inter.woff2",
  ]);
});

test("gzipBytes is smaller than the raw size for repeated text", () => {
  const text = "chat page ".repeat(1000);
  expect(gzipBytes(text)).toBeGreaterThan(0);
  expect(gzipBytes(text)).toBeLessThan(text.length);
});

// A fake server: each path (with its query) answers with its own text, or 404 if not in the map.
function fakeFetch(files) {
  return async (url) => {
    const { pathname, search } = new URL(url);
    const path = pathname + search;
    const body = files[path];
    return body === undefined ? new Response("missing", { status: 404 }) : new Response(body);
  };
}

const PAGE = `<script src="/a.js"></script><link rel="stylesheet" href="/b.css"/>`;

test("measure sums the page and its assets", async () => {
  const files = { "/c/size-check": PAGE, "/a.js": "console.log(1)", "/b.css": "body{}" };
  const { total, rows } = await measure("http://localhost:3999", fakeFetch(files));
  expect(rows.map(([path]) => path)).toEqual(["/c/size-check", "/a.js", "/b.css"]);
  expect(total).toBe(gzipBytes(PAGE) + gzipBytes("console.log(1)") + gzipBytes("body{}"));
});

test("measure counts preloads from the Link header too", async () => {
  // Next.js sends the font preload as an HTTP header, not as a <link> tag in the HTML.
  const font = "</_next/static/media/inter.woff2>; rel=preload; as=\"font\"; crossorigin=\"\"";
  const files = { "/c/size-check": "<p>hi</p>", "/_next/static/media/inter.woff2": "font bytes" };
  const fetchFn = async (url) => {
    const response = await fakeFetch(files)(url);
    if (new URL(url).pathname === "/c/size-check") response.headers.set("Link", font);
    return response;
  };
  const { rows } = await measure("http://localhost:3999", fetchFn);
  expect(rows.map(([path]) => path)).toEqual(["/c/size-check", "/_next/static/media/inter.woff2"]);
});

test("fails when an asset is missing", async () => {
  const files = { "/c/size-check": PAGE, "/a.js": "console.log(1)" };
  await expect(measure("http://localhost:3999", fakeFetch(files))).rejects.toThrow("/b.css");
});

// Story 8.3: the landing page (with its photos) must stay under 1 MB on mobile (FR-31).
const SRCSET =
  "/_next/image?url=a.jpg&amp;w=640&amp;q=75 640w, /_next/image?url=a.jpg&amp;w=828&amp;q=75 828w, " +
  "/_next/image?url=a.jpg&amp;w=1200&amp;q=75 1200w";

test("imagePaths picks the mobile-sized copy of each photo", () => {
  const html = `<img alt="a" srcSet="${SRCSET}" src="/_next/image?url=a.jpg&amp;w=1200&amp;q=75"/>`;
  expect(imagePaths(html)).toEqual(["/_next/image?url=a.jpg&w=828&q=75"]);
});

test("imagePaths falls back to src when there is no srcset", () => {
  expect(imagePaths(`<img alt="logo" src="/logo.png?v=1&amp;x=2"/>`)).toEqual(["/logo.png?v=1&x=2"]);
});

test("an image preload link is not counted twice", () => {
  // React adds a preload for the first photo; imagePaths already counts it at the mobile width.
  const html = `<link rel="preload" as="image" href="/_next/image?url=a.jpg&amp;w=3840&amp;q=75"/>`;
  expect(assetPaths(html)).toEqual([]);
});

test("measure counts photos and asks for WebP", async () => {
  const page = `<img alt="a photo" src="/p.jpg"/>`;
  const accepts = {};
  const files = { "/": page, "/p.jpg": "photo bytes" };
  const fetchFn = async (url, init) => {
    accepts[new URL(url).pathname] = init?.headers?.Accept ?? "";
    return fakeFetch(files)(url);
  };
  const { rows } = await measure("http://localhost:3999", fetchFn, "/");
  expect(rows.map(([path]) => path)).toEqual(["/", "/p.jpg"]);
  expect(accepts["/p.jpg"]).toContain("image/webp");
});
