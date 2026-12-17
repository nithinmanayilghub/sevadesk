// The page size check. Two pages, two limits:
// - The Chat Page (NFR-6): the first load of /c/{slug} must be at most 200 KB gzip. Customers
//   open it on cheap phones and slow mobile data, so every KB counts.
// - The landing page (FR-31, Story 8.3): under 1 MB on mobile, photos included. Each photo
//   counts once, at the width a phone downloads, in WebP (what Next serves to a phone).
//
// How: start the production build (`next start`), fetch one Chat Page, find every file the
// browser must download for it (scripts, stylesheets, preloads in the HTML or in the Link
// header, e.g. the font), gzip each one, and
// add them up. Exit 1 if the total is over the limit, so CI fails.
//
// Run: npm run build && npm run check:chat-size
// (The file and script keep their old names: backend/tests/unit/test_ci_workflow.py checks them.)
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import { gzipSync } from "node:zlib";

// Any slug works for the Chat Page: an unknown one shows "Chat page not found", which loads
// the same files.
export const PAGES = [
  { path: "/c/size-check", limit: 204_800, rule: "NFR-6" }, // 200 KB
  { path: "/", limit: 1_048_576, rule: "FR-31" }, // 1 MB
];
const PORT = 3999;
// A phone about 414 px wide at 2x pixels asks for about 828 px wide photos.
export const MOBILE_IMAGE_WIDTH = 828;
// Next's image server sends WebP only to a browser that says it accepts WebP.
const IMAGE_ACCEPT = "image/avif,image/webp,*/*";

// A path on our own server ("/_next/..."), not a full URL to another site ("//cdn...").
function isOwnPath(value) {
  return value.startsWith("/") && !value.startsWith("//");
}

function attribute(tag, name) {
  const match = tag.match(new RegExp(`\\s${name}=["']([^"']*)["']`, "i"));
  // HTML writes "&" inside an attribute as "&amp;"; the real URL has a plain "&".
  return match ? match[1].replaceAll("&amp;", "&") : null;
}

/** Every file the browser downloads at first load, from the page HTML. No duplicates. */
export function assetPaths(html) {
  const paths = new Set();
  for (const [tag] of html.matchAll(/<script\b[^>]*>/gi)) {
    // nomodule scripts are for very old browsers only: modern phones skip them.
    if (/\snomodule\b/i.test(tag)) continue;
    const src = attribute(tag, "src");
    if (src && isOwnPath(src)) paths.add(src);
  }
  for (const [tag] of html.matchAll(/<link\b[^>]*>/gi)) {
    const rel = (attribute(tag, "rel") ?? "").toLowerCase();
    const href = attribute(tag, "href");
    // An image preload is skipped: imagePaths counts that photo once, at the phone's width.
    if (rel === "preload" && (attribute(tag, "as") ?? "").toLowerCase() === "image") continue;
    if ((rel === "stylesheet" || rel === "preload") && href && isOwnPath(href)) paths.add(href);
  }
  return [...paths];
}

/** Every photo on the page, as the copy a phone downloads: from srcset, the smallest width that
 * is at least MOBILE_IMAGE_WIDTH (or the largest, if all are smaller); with no srcset, src. */
export function imagePaths(html) {
  const paths = new Set();
  for (const [tag] of html.matchAll(/<img\b[^>]*>/gi)) {
    const candidates = (attribute(tag, "srcset") ?? "")
      .split(",")
      .map((part) => part.trim().split(/\s+/))
      .filter(([url, width]) => url && width?.endsWith("w"))
      .map(([url, width]) => ({ url, width: Number.parseInt(width, 10) }))
      .sort((a, b) => a.width - b.width);
    const pick = candidates.find((c) => c.width >= MOBILE_IMAGE_WIDTH) ?? candidates.at(-1);
    const path = pick?.url ?? attribute(tag, "src");
    if (path && isOwnPath(path)) paths.add(path);
  }
  return [...paths];
}

/** Preloads from the HTTP Link header, e.g. `</font.woff2>; rel=preload; as="font"`.
 * Next.js sends the font preload there, not as a <link> tag in the HTML. */
export function linkHeaderPaths(header) {
  const paths = [];
  for (const [, path, params] of (header ?? "").matchAll(/<([^>]*)>([^,]*)/g)) {
    if (/;\s*rel="?preload"?/i.test(params) && isOwnPath(path)) paths.push(path);
  }
  return paths;
}

/** The size in bytes after gzip: about what travels over the network. */
export function gzipBytes(data) {
  return gzipSync(data).length;
}

async function fetchBytes(url, fetchFn, init) {
  const response = await fetchFn(url, init);
  if (response.status !== 200) {
    throw new Error(`${new URL(url).pathname} answered ${response.status}, not 200`);
  }
  return { bytes: new Uint8Array(await response.arrayBuffer()), link: response.headers.get("Link") };
}

/** Fetch the page and every file it loads. Returns the total and one row per file. */
export async function measure(baseUrl, fetchFn, pagePath = PAGES[0].path) {
  const page = await fetchBytes(`${baseUrl}${pagePath}`, fetchFn);
  const rows = [[pagePath, gzipBytes(page.bytes)]];
  const html = new TextDecoder().decode(page.bytes);
  const paths = new Set([...assetPaths(html), ...linkHeaderPaths(page.link)]);
  for (const path of paths) {
    rows.push([path, gzipBytes((await fetchBytes(`${baseUrl}${path}`, fetchFn)).bytes)]);
  }
  for (const path of imagePaths(html)) {
    const photo = await fetchBytes(`${baseUrl}${path}`, fetchFn, { headers: { Accept: IMAGE_ACCEPT } });
    rows.push([path, photo.bytes.length]); // already compressed: count the real bytes
  }
  const total = rows.reduce((sum, [, bytes]) => sum + bytes, 0);
  return { total, rows };
}

async function waitForServer(url, seconds) {
  for (let i = 0; i < seconds * 2; i++) {
    try {
      await fetch(url);
      return;
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 500)); // not up yet
    }
  }
  throw new Error(`the server did not start within ${seconds} s`);
}

async function main() {
  // No shell: start Node itself with Next's own start file. Works the same on Linux and Windows.
  const nextBin = createRequire(import.meta.url).resolve("next/dist/bin/next");
  const server = spawn(process.execPath, [nextBin, "start", "-p", String(PORT)], { stdio: "ignore" });
  const baseUrl = `http://localhost:${PORT}`;
  try {
    await waitForServer(`${baseUrl}${PAGES[0].path}`, 60);
    for (const { path: pagePath, limit, rule } of PAGES) {
      const { total, rows } = await measure(baseUrl, fetch, pagePath);
      console.log(`\n${pagePath}`);
      for (const [path, bytes] of rows) console.log(`${String(bytes).padStart(8)}  ${path}`);
      console.log(`${String(total).padStart(8)}  TOTAL (limit ${limit})`);
      if (total > limit) {
        console.error(`${pagePath} first load is ${total} bytes: over the ${limit} limit (${rule}).`);
        process.exitCode = 1;
      }
    }
  } finally {
    server.kill();
  }
}

// Run main() only when started as a script, not when a test imports this file.
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((error) => {
    console.error(error.message);
    process.exitCode = 1;
  });
}
