// @vitest-environment node
import { readdirSync, readFileSync } from "node:fs";
import path from "node:path";

/**
 * The rendering baseline (ADR-0004 §6, ARCH-12): route files in src/app are Server Components that render static
 * content and mount feature client components, and API data loads in the browser. So src/app holds no Route
 * Handler, no request made with `fetch`, no Server Action, and no server-side Clerk (`auth()` and the rest of
 * @clerk/nextjs/server), and nothing that makes a page render per request or cache data on the server: the
 * request-time APIs (`cookies`, `headers`, `draftMode`, `connection`), route segment config (`dynamic`,
 * `revalidate`, `fetchCache`, the edge `runtime`), `"use cache"`, `unstable_cache`, `unstable_noStore`, and a page's
 * `searchParams` prop. A Server Component that a page imports from anywhere else would do the same, so the rest
 * of src is scanned too, all but `fetch` (the browser's API client uses it). `next build` prerenders every other
 * page as static; `/sign-in` and `/sign-up` are rendered on demand (`ƒ` in its output). The proxy (src/proxy.ts)
 * is the one place that reads a request on the server. Fetching on the server is a deliberate change: it needs
 * an ADR, and an edit to this test.
 */
const ROUTE_HANDLER = /^route\.[cm]?[jt]sx?$/;

const USE_SERVER = 'a Server Action (a "use server" directive)';
const CLERK_SERVER = "a server-side Clerk import (@clerk/nextjs/server)";
const NEXT_HEADERS = "a request-time API (cookies, headers, or draftMode from next/headers)";
const CONNECTION = "connection() from next/server";
const DYNAMIC = "route segment config (export const dynamic)";
const REVALIDATE = "route segment config (export const revalidate)";
const USE_CACHE = 'a "use cache" directive';
const NO_STORE = "unstable_noStore";
const SEARCH_PARAMS = "a read of searchParams (the page renders per request)";
const FETCH_CACHE = "route segment config (export const fetchCache)";
const RUNTIME = "the edge runtime (export const runtime)";
const DATA_CACHE = "unstable_cache";
const SERVER_FETCH = "a request made in a route file (API data loads in the browser)";

/** Next.js passes the searchParams prop to a page only (page.tsx), so only a page can read it. */
const PAGE = /^page\.[cm]?[jt]sx?$/;

// The scan reads one line at a time, so each pattern matches within a line. An import that Prettier wraps is
// recognized by its last line (`} from "next/headers";`); for next/server, by the call `connection()`. The third
// element, if there is one, names the files a pattern applies to.
const BREAKS_THE_BASELINE: [string, RegExp, RegExp?][] = [
  [USE_SERVER, /(?:^|[{;])\s*["']use server["']/],
  [CLERK_SERVER, /\b(?:from|import|require)\b\s*\(?\s*["'`]@clerk\/nextjs\/server\b/],
  [NEXT_HEADERS, /\b(?:from|import|require)\b\s*\(?\s*["'`]next\/headers\b/],
  [CONNECTION, /\bconnection\s*\(\s*\)|\{[^}]*\bconnection\b[^}]*\}\s*from\s*["'`]next\/server\b/],
  [DYNAMIC, /\bexport\s+(?:const|let|var)\s+dynamic\b/],
  [REVALIDATE, /\bexport\s+(?:const|let|var)\s+revalidate\b/],
  [USE_CACHE, /(?:^|[{;])\s*["']use cache\b/],
  [NO_STORE, /\bunstable_noStore\b/],
  [DATA_CACHE, /\bunstable_cache\b/],
  [FETCH_CACHE, /\bexport\s+(?:const|let|var)\s+fetchCache\b/],
  // The edge runtime renders a page per request, whatever else the page does. "nodejs", the default, does not.
  [RUNTIME, /\bexport\s+(?:const|let|var)\s+runtime\s*=\s*["'](?:experimental-)?edge\b/],
  // `globalThis.fetch(` too; `prefetch(` and `refetch(` are other words.
  [SERVER_FETCH, /\bfetch\s*\(/],
  // Any mention in a page: Prettier puts a destructured prop on a line of its own (`  searchParams,`). Elsewhere
  // the name can be what useSearchParams() returns, which keeps a page static up to the nearest Suspense boundary.
  [SEARCH_PARAMS, /\bsearchParams\b/, PAGE],
];

/** What breaks the baseline in `code`, the content of a file named `name`, with the line of each finding. */
function findings(name: string, code: string): { line: number; what: string }[] {
  return code
    .split("\n")
    .flatMap((text, index) =>
      BREAKS_THE_BASELINE.filter(
        ([, pattern, names]) => (!names || names.test(name)) && pattern.test(text),
      ).map(([what]) => ({ line: index + 1, what })),
    );
}

// Each pattern needs code it must recognize, and a near miss it must let through (a pattern that matched
// everything, or nothing, would pass the scan of src/app).
const RECOGNIZED: [string, string[]][] = [
  ['"use server";', [USE_SERVER]],
  ["'use server'", [USE_SERVER]],
  ['async function save() {\n  "use server";\n}', [USE_SERVER]],
  ['async function save() { "use server"; }', [USE_SERVER]],
  ['import { auth } from "@clerk/nextjs/server";', [CLERK_SERVER]],
  ['const { auth } = await import("@clerk/nextjs/server");', [CLERK_SERVER]],
  ["const clerk = require('@clerk/nextjs/server/internal');", [CLERK_SERVER]],
  ['import { cookies } from "next/headers";', [NEXT_HEADERS]],
  ["import { headers, draftMode } from 'next/headers'", [NEXT_HEADERS]],
  ['} from "next/headers";', [NEXT_HEADERS]],
  ['const { cookies } = await import("next/headers");', [NEXT_HEADERS]],
  ['import { connection } from "next/server";', [CONNECTION]],
  ["import { after, connection } from 'next/server';", [CONNECTION]],
  ["await connection();", [CONNECTION]],
  ['export const dynamic = "force-dynamic";', [DYNAMIC]],
  ["export const dynamic = 'force-static'", [DYNAMIC]],
  ["export const revalidate = 60;", [REVALIDATE]],
  ["export const revalidate = false;", [REVALIDATE]],
  ['export const fetchCache = "force-cache";', [FETCH_CACHE]],
  ['export const runtime = "edge";', [RUNTIME]],
  ["export const runtime = 'experimental-edge'", [RUNTIME]],
  ['const projects = await fetch(`${origin}/api/v1/projects`, { cache: "no-store" });', [SERVER_FETCH]],
  ["await globalThis.fetch(url);", [SERVER_FETCH]],
  ['import { unstable_cache } from "next/cache";', [DATA_CACHE]],
  ["const cached = unstable_cache(load);", [DATA_CACHE]],
  ['"use cache";', [USE_CACHE]],
  ["'use cache: remote'", [USE_CACHE]],
  ['async function load() {\n  "use cache";\n}', [USE_CACHE]],
  ['import { unstable_noStore as noStore } from "next/cache";', [NO_STORE]],
  ["unstable_noStore();", [NO_STORE]],
  ["export default async function Page({ searchParams }: Props) {", [SEARCH_PARAMS]],
  ["const { q } = await props.searchParams;", [SEARCH_PARAMS]],
];

const NEAR_MISSES: [string, string][] = [
  ['import { SignIn } from "@clerk/nextjs";', CLERK_SERVER],
  ['import { ClerkProvider } from "@clerk/nextjs";', CLERK_SERVER],
  ['import { x } from "@clerk/nextjs/errors";', CLERK_SERVER],
  ['// no "use server" here', USE_SERVER],
  ['const directive = "use server";', USE_SERVER],
  ['"use client";', USE_SERVER],
  ['import { headers } from "./headers";', NEXT_HEADERS],
  ['import type { Cookie } from "../next/headers";', NEXT_HEADERS],
  ['import { userAgent } from "next/server";', CONNECTION],
  ['const connectionLabel = "online";', CONNECTION],
  ['const dynamic = "force-dynamic";', DYNAMIC],
  ["export const dynamicParams = false;", DYNAMIC],
  ["const revalidate = 60;", REVALIDATE],
  ["export const revalidated = true;", REVALIDATE],
  ["const fetchCache = new Map();", FETCH_CACHE],
  ['export const runtime = "nodejs";', RUNTIME],
  ["router.prefetch(href); await refetch();", SERVER_FETCH],
  ['const cacheLabel = "unstable_cached";', DATA_CACHE],
  ['const directive = "use cache";', USE_CACHE],
  ['// no "use cache" here', USE_CACHE],
  ['const noStoreLabel = "no store";', NO_STORE],
  ["const query = useSearchParams();", SEARCH_PARAMS],
  ["const query = new URLSearchParams(window.location.search);", SEARCH_PARAMS],
];

// Where a pattern applies: the searchParams prop is a page's own, and every other pattern applies to every file.
const BY_FILE: [string, string, string[]][] = [
  ["page.tsx", "  searchParams,", [SEARCH_PARAMS]],
  ["page.tsx", "  const { status } = await searchParams;", [SEARCH_PARAMS]],
  ["page.jsx", "export default function Page({ searchParams }) {", [SEARCH_PARAMS]],
  ["return-banner.tsx", "  const searchParams = useSearchParams();", []],
  ["return-banner.tsx", '  return <p>{searchParams.get("status")}</p>;', []],
  ["layout.tsx", "  searchParams,", []],
  ["my-page.tsx", "  searchParams,", []],
  ["return-banner.tsx", 'import { cookies } from "next/headers";', [NEXT_HEADERS]],
];

const srcDir = import.meta.dirname;
const appDir = path.join(srcDir, "app");

function files(dir = appDir): string[] {
  return readdirSync(dir, { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(dir, entry.name);
    return entry.isDirectory() ? files(file) : [file];
  });
}

const isSource = (file: string) => /\.[cm]?[jt]sx?$/.test(file) && !/\.(?:test|d)\.[cm]?[jt]sx?$/.test(file);
const relative = (file: string) => path.relative(srcDir, file);

describe("route files stay static Server Components (ADR-0004 §6)", () => {
  it("scans the route files", () => {
    expect(files().map(relative)).toEqual(
      expect.arrayContaining(["app/layout.tsx", "app/page.tsx", "app/dashboard/page.tsx"]),
    );
  });

  it("defines no Route Handler in src/app", () => {
    const found = files()
      .filter((file) => ROUTE_HANDLER.test(path.basename(file)))
      .map(relative);
    expect(
      found,
      "Route Handlers are not part of the rendering baseline: the API is the Python service. See ADR-0004 §6.",
    ).toEqual([]);
  });

  it("has no Server Action, no server-side Clerk import, and no per-request or caching API in src/app", () => {
    const found = files()
      .filter(isSource)
      .flatMap((file) =>
        findings(path.basename(file), readFileSync(file, "utf8")).map(
          ({ line, what }) => `${relative(file)}:${line} has ${what}`,
        ),
      );
    expect(
      found,
      "Load data in the browser (useApi, useResource). Fetching on the server needs an ADR: see ADR-0004 §6.",
    ).toEqual([]);
  });

  it("has no server-side request or cache API elsewhere in src, which a page could import", () => {
    const found = files(srcDir)
      .filter(isSource)
      .filter((file) => !file.startsWith(appDir + path.sep) && relative(file) !== "proxy.ts")
      .flatMap((file) =>
        findings(path.basename(file), readFileSync(file, "utf8"))
          .filter(({ what }) => what !== SERVER_FETCH)
          .map(({ line, what }) => `${relative(file)}:${line} has ${what}`),
      );
    expect(found, "Only the proxy reads a request on the server: see ADR-0004 §6.").toEqual([]);
  });

  // In a page, where every pattern applies.
  it.each(RECOGNIZED)("recognizes %s", (code, expected) => {
    expect(findings("page.tsx", code).map(({ what }) => what)).toEqual(expected);
  });

  it("lets the client-side Clerk package, other strings, and near misses of the patterns through", () => {
    for (const [code] of NEAR_MISSES) {
      expect(findings("page.tsx", code), code).toEqual([]);
    }
  });

  it.each(BY_FILE)("in a file named %s, finds in %j: %j", (name, code, expected) => {
    expect(findings(name, code).map(({ what }) => what)).toEqual(expected);
  });

  it("has code to recognize and a near miss to let through for every pattern", () => {
    const patterns = BREAKS_THE_BASELINE.map(([what]) => what).sort();
    expect([...new Set(RECOGNIZED.flatMap(([, what]) => what))].sort()).toEqual(patterns);
    expect([...new Set(NEAR_MISSES.map(([, what]) => what))].sort()).toEqual(patterns);
  });

  it("matches the route handler file names Next.js recognizes, and nothing else", () => {
    for (const name of ["route.ts", "route.tsx", "route.js", "route.jsx"]) {
      expect(name).toMatch(ROUTE_HANDLER);
    }
    for (const name of ["page.tsx", "route.test.ts", "routes.ts", "my-route.ts", "route.css"]) {
      expect(name).not.toMatch(ROUTE_HANDLER);
    }
  });
});
