import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";

import { ALLOWED_ON_DEMAND, describeOnDemandPages, onDemandPages, readBuildManifests } from "../lib/static-pages.mjs";

const repo = path.resolve(import.meta.dirname, "../..");

/** An app-path-routes-manifest: Next's key is the page file's route, its value the route (`/dashboard/page` -> `/dashboard`). */
const appRoutes = (...routes) => Object.fromEntries(routes.map((route) => [`${route === "/" ? "" : route}/page`, route]));
/** A prerender-manifest of version 4 whose `routes` hold these routes, each with the fields Next 16 writes for a static page. */
const prerendered = (...routes) => ({
  version: 4,
  routes: Object.fromEntries(
    routes.map((route) => [route, { routeType: "page", response: "complete", compute: "static", initialRevalidateSeconds: false, srcRoute: route, dataRoute: `${route === "/" ? "/index" : route}.rsc` }]),
  ),
  dynamicRoutes: {},
  notFoundRoutes: [],
});

test("a build whose pages are all prerendered passes", () => {
  assert.deepEqual(onDemandPages(appRoutes("/", "/about", "/dashboard"), prerendered("/", "/about", "/dashboard")), []);
});

test("a page that renders on demand is reported by its route, and each one is", () => {
  const app = appRoutes("/", "/about", "/dashboard", "/settings");
  assert.deepEqual(onDemandPages(app, prerendered("/", "/about", "/settings")), ["/dashboard"]);
  assert.deepEqual(onDemandPages(app, prerendered("/", "/settings")), ["/about", "/dashboard"]);
  assert.deepEqual(onDemandPages(app, prerendered()), ["/", "/about", "/dashboard", "/settings"], "nothing prerendered: every page");
});

test("what a failed check says: each route by name, that a page was expected to be prerendered, and where to read on", () => {
  const one = describeOnDemandPages(["/dashboard"]);
  assert.match(one, /^a page was expected to be prerendered, and the build renders it on demand:\n {2}- \/dashboard\n/);
  assert.match(one, /apps\/web\/src\/rendering-baseline\.test\.ts/);
  assert.match(one, /ALLOWED_ON_DEMAND in scripts\/lib\/static-pages\.mjs/);
  const two = describeOnDemandPages(["/about", "/dashboard"]);
  assert.match(two, /^2 pages were expected to be prerendered, and the build renders them on demand:\n {2}- \/about\n {2}- \/dashboard\n/);
});

// What Clerk's pages are, in the template's own build: the allowlist is these two and nothing else.
test("the two Clerk pages render on demand on purpose, and only those", () => {
  assert.deepEqual(ALLOWED_ON_DEMAND, ["/sign-in/[[...sign-in]]", "/sign-up/[[...sign-up]]"]);
  const app = appRoutes("/", "/sign-in/[[...sign-in]]", "/sign-up/[[...sign-up]]");
  assert.deepEqual(onDemandPages(app, prerendered("/")), [], "allowed, though they are not prerendered");
  assert.deepEqual(onDemandPages(app, prerendered("/"), []), ["/sign-in/[[...sign-in]]", "/sign-up/[[...sign-up]]"], "a control: without the allowlist they are reported");
  // The match is the whole route, not a prefix: a page next to them is not excused by them.
  const others = appRoutes("/sign-in", "/sign-in/[[...sign-in]]/extra", "/sign-in/other", "/sign-up/[[...rest]]");
  assert.deepEqual(onDemandPages(others, prerendered()), ["/sign-in", "/sign-in/[[...sign-in]]/extra", "/sign-in/other", "/sign-up/[[...rest]]"]);
});

// The routes of the template's own `next build` (Next 16, local, 2026-12-07), one per line: every page prerendered but
// the two Clerk pages, which render on demand. A pack's pages go with the pack.
const TEMPLATE_APP_ROUTES = {
  "/_global-error/page": "/_global-error",
  "/_not-found/page": "/_not-found",
  "/billing/page": "/billing", // pack:stripe
  "/billing/success/page": "/billing/success", // pack:stripe
  "/dashboard/page": "/dashboard",
  "/icon.svg/route": "/icon.svg",
  "/integrations/page": "/integrations",
  "/page": "/",
  "/pro/page": "/pro", // pack:stripe
  "/sign-in/[[...sign-in]]/page": "/sign-in/[[...sign-in]]",
  "/sign-up/[[...sign-up]]/page": "/sign-up/[[...sign-up]]",
};
const TEMPLATE_PRERENDERED = [
  "/",
  "/_global-error",
  "/_not-found",
  "/billing", // pack:stripe
  "/billing/success", // pack:stripe
  "/dashboard",
  "/icon.svg",
  "/integrations",
  "/pro", // pack:stripe
];

test("the template's own build: every other page prerendered, and exactly the two allowed ones on demand", () => {
  assert.equal(Object.keys(TEMPLATE_APP_ROUTES).length, TEMPLATE_PRERENDERED.length + ALLOWED_ON_DEMAND.length);
  assert.deepEqual(onDemandPages(TEMPLATE_APP_ROUTES, prerendered(...TEMPLATE_PRERENDERED), []), ["/sign-in/[[...sign-in]]", "/sign-up/[[...sign-up]]"]);
  assert.deepEqual(onDemandPages(TEMPLATE_APP_ROUTES, prerendered(...TEMPLATE_PRERENDERED)), []);
  // The same build with one more page that reads the request: only that one is reported.
  assert.deepEqual(onDemandPages(TEMPLATE_APP_ROUTES, prerendered(...TEMPLATE_PRERENDERED.filter((route) => route !== "/dashboard"))), ["/dashboard"]);
});

test("a route with a dynamic segment is prerendered when some of its paths were (generateStaticParams)", () => {
  const app = appRoutes("/docs/[slug]", "/blog/[slug]");
  const manifest = prerendered("/");
  manifest.routes["/docs/intro"] = { routeType: "page", srcRoute: "/docs/[slug]" };
  assert.deepEqual(onDemandPages(app, manifest), ["/blog/[slug]"]);
});

test("a route with a dynamic segment that made no path is static when it answers no other (dynamicParams = false)", () => {
  const app = appRoutes("/", "/docs/[slug]");
  // What Next 16 writes of such a route: `false`, and `null` for one that renders the paths it was not given.
  const withFallback = (fallback) => ({ ...prerendered("/"), dynamicRoutes: { "/docs/[slug]": { fallback, dataRoute: "/docs/[slug].rsc" } } });
  assert.deepEqual(onDemandPages(app, withFallback(false)), []);
  assert.deepEqual(onDemandPages(app, withFallback(null)), ["/docs/[slug]"]);
  assert.deepEqual(onDemandPages(app, withFallback("/docs/[slug].html")), ["/docs/[slug]"]);
  assert.deepEqual(onDemandPages(app, { ...prerendered("/"), dynamicRoutes: undefined }), ["/docs/[slug]"], "nothing said of it: reported");
});

test("a manifest of another version is refused, not read: a Next upgrade must not pass every page by accident", () => {
  const app = appRoutes("/", "/dashboard");
  assert.throws(() => onDemandPages(app, { ...prerendered("/", "/dashboard"), version: 5 }), /prerender manifest has version 5, and this check reads version 4.*update scripts\/lib\/static-pages\.mjs/);
  assert.throws(() => onDemandPages(app, { ...prerendered("/", "/dashboard"), version: 3 }), /version 3/);
  assert.throws(() => onDemandPages(app, { ...prerendered("/", "/dashboard"), version: "4" }), /version "4"/);
  assert.throws(() => onDemandPages(app, { routes: {} }), /version undefined/);
  assert.throws(() => onDemandPages(app, null), /version undefined/);
  assert.throws(() => onDemandPages(app, { version: 4, routes: ["/"] }), /no `routes` object/);
  assert.deepEqual(onDemandPages(app, prerendered("/", "/dashboard")), [], "a control: version 4 is read");
});

test("a manifest of pages that is not one, or lists none, is refused too", () => {
  assert.throws(() => onDemandPages([], prerendered("/")), /does not map page files to routes/);
  assert.throws(() => onDemandPages({ "/page": 1 }, prerendered("/")), /does not map page files to routes/);
  assert.throws(() => onDemandPages({}, prerendered("/")), /lists no routes/);
});

function nextDir(t, files = {}) {
  const dir = mkdtempSync(path.join(tmpdir(), "static-pages-"));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const next = path.join(dir, ".next");
  mkdirSync(next);
  for (const [name, content] of Object.entries(files)) writeFileSync(path.join(next, name), typeof content === "string" ? content : JSON.stringify(content));
  return next;
}

test("both manifests are read from the .next directory", (t) => {
  const next = nextDir(t, { "app-path-routes-manifest.json": appRoutes("/", "/about"), "prerender-manifest.json": prerendered("/", "/about") });
  const { appPathRoutes, prerender } = readBuildManifests(next);
  assert.deepEqual(onDemandPages(appPathRoutes, prerender), []);
  assert.deepEqual(appPathRoutes, { "/page": "/", "/about/page": "/about" });
  assert.equal(prerender.version, 4);
});

test("manifests that are not there say which, and the command that writes them", (t) => {
  const none = nextDir(t);
  assert.throws(
    () => readBuildManifests(none),
    (error) =>
      error.message.includes(path.join(none, "app-path-routes-manifest.json")) &&
      error.message.includes(path.join(none, "prerender-manifest.json")) &&
      /were not found: the web build writes them, so run `pnpm --filter web build` first \(`pnpm build:check` does\)/.test(error.message),
  );
  const onlyApp = nextDir(t, { "app-path-routes-manifest.json": appRoutes("/") });
  assert.throws(
    () => readBuildManifests(onlyApp),
    (error) => error.message.includes("prerender-manifest.json") && !error.message.includes("app-path-routes-manifest.json") && /was not found: .*run `pnpm --filter web build` first/.test(error.message),
  );
  const broken = nextDir(t, { "app-path-routes-manifest.json": "{ not json", "prerender-manifest.json": prerendered("/") });
  assert.throws(() => readBuildManifests(broken), /app-path-routes-manifest\.json is not valid JSON .*run `pnpm --filter web build` again/);
});

/**
 * `pnpm build:check` itself, in a copy of scripts/ whose `pnpm` builds nothing: the check then reads the manifests the
 * test wrote where `next build` writes them, so what is pinned is that build:check runs the check, between the build
 * and the bundle scan, and stops on what it finds.
 */
function runBuildCheck(t, files) {
  const root = mkdtempSync(path.join(tmpdir(), "build-check-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  cpSync(path.join(repo, "scripts"), path.join(root, "scripts"), { recursive: true });
  const next = path.join(root, "apps/web/.next");
  mkdirSync(path.join(next, "static"), { recursive: true }); // an empty bundle, for the scan after the check
  for (const [name, content] of Object.entries(files)) writeFileSync(path.join(next, name), JSON.stringify(content));
  const bin = path.join(root, "bin");
  mkdirSync(bin);
  writeFileSync(path.join(bin, "pnpm"), "#!/bin/sh\nexit 0\n", { mode: 0o755 });
  return spawnSync(process.execPath, [path.join(root, "scripts/build-check.mjs")], {
    cwd: root,
    env: { ...process.env, PATH: `${bin}${path.delimiter}${process.env.PATH}` },
    encoding: "utf8",
  });
}

const posixOnly = { skip: process.platform === "win32" && "a POSIX shell script stands in for pnpm" };

test("build:check stops after the build, naming the page, when a page renders on demand", posixOnly, (t) => {
  const run = runBuildCheck(t, { "app-path-routes-manifest.json": appRoutes("/", "/about", "/leak"), "prerender-manifest.json": prerendered("/", "/about") });
  assert.equal(run.status, 1, run.stdout + run.stderr);
  assert.match(run.stderr, /^build:check: a page was expected to be prerendered, and the build renders it on demand:\n {2}- \/leak\n/m);
  assert.match(run.stdout, /build:check: prerender check\n/);
  assert.doesNotMatch(run.stdout, /bundle scan/, "the scan ran after a failed check");
});

test("build:check stops when the build wrote no manifests to check", posixOnly, (t) => {
  const run = runBuildCheck(t, {});
  assert.equal(run.status, 1, run.stdout + run.stderr);
  assert.match(run.stderr, /^build:check: could not check that every page is prerendered: .* were not found/m);
  assert.doesNotMatch(run.stdout, /bundle scan/);
});

test("a control: build:check passes a build whose pages are all prerendered, through to the bundle scan", posixOnly, (t) => {
  const run = runBuildCheck(t, {
    "app-path-routes-manifest.json": appRoutes("/", "/about", "/sign-in/[[...sign-in]]"),
    "prerender-manifest.json": prerendered("/", "/about"),
  });
  assert.equal(run.status, 0, run.stdout + run.stderr);
  assert.match(run.stdout, /build:check: prerender check\nbuild:check: bundle scan self-test\n[^]*build:check: passed\./);
});
