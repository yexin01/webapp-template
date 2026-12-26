/**
 * "Every page is prerendered", checked on the build that `pnpm build:check` has just made. The rendering baseline
 * (ADR-0004 §6) is that `next build` prerenders every page as static, and apps/web/src/rendering-baseline.test.ts
 * enforces it by reading the source. A dynamic API reached through an import, or a route segment option, still
 * turns a page into on-demand rendering without that test noticing, so this reads what the build did instead:
 * every route of `.next/app-path-routes-manifest.json` (its values) must be one that Next prerendered
 * (`.next/prerender-manifest.json`, `routes`), or be on the allowlist below.
 *
 * Both files are Next's own build output, not a documented interface. The prerender manifest is read at version
 * 4 and refused at any other, so a Next upgrade that changes the format fails loudly instead of letting every
 * page through.
 */
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

/**
 * The pages that render on demand on purpose. Clerk's sign-in and sign-up pages are optional catch-all routes
 * (Clerk's flows run on sub-paths) with no `generateStaticParams`, so Next renders them per request. That is the
 * authentication design's choice (prerendering them, with `generateStaticParams` for example, is its to decide),
 * not an accident, and the build accepts it as it is. A prerendered page is never an error, so an entry stays
 * harmless if its page is prerendered later.
 */
export const ALLOWED_ON_DEMAND = ["/sign-in/[[...sign-in]]", "/sign-up/[[...sign-up]]"];

const PRERENDER_MANIFEST_VERSION = 4;
const APP_ROUTES_FILE = "app-path-routes-manifest.json";
const PRERENDER_FILE = "prerender-manifest.json";
const BUILD_COMMAND = "pnpm --filter web build";

const isRecord = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * The routes that are neither prerendered nor allowed to render on demand, in manifest order.
 * @param appPathRoutes the parsed app-path-routes-manifest.json: `{ "/dashboard/page": "/dashboard", ... }`
 * @param prerender the parsed prerender-manifest.json: `{ version: 4, routes: { "/dashboard": {...}, ... } }`
 * @throws when either manifest is not in the format this check reads, which would otherwise pass every page
 */
export function onDemandPages(appPathRoutes, prerender, allowed = ALLOWED_ON_DEMAND) {
  if (!isRecord(prerender) || prerender.version !== PRERENDER_MANIFEST_VERSION) {
    throw new Error(
      `the prerender manifest has version ${JSON.stringify(isRecord(prerender) ? prerender.version : undefined)}, and this check reads version ${PRERENDER_MANIFEST_VERSION}: Next.js changed its build output, so update scripts/lib/static-pages.mjs before a pass can be trusted`,
    );
  }
  if (!isRecord(prerender.routes)) throw new Error("the prerender manifest has no `routes` object: Next.js changed its build output, so update scripts/lib/static-pages.mjs");
  if (!isRecord(appPathRoutes) || !Object.values(appPathRoutes).every((route) => typeof route === "string")) {
    throw new Error("the app path routes manifest does not map page files to routes: Next.js changed its build output, so update scripts/lib/static-pages.mjs");
  }
  const pages = [...new Set(Object.values(appPathRoutes))];
  if (pages.length === 0) throw new Error("the app path routes manifest lists no routes, so there is nothing to check: the build produced no pages");
  // A route with a dynamic segment is prerendered when some of its paths were (`generateStaticParams`): the
  // prerendered entries name their route as `srcRoute`. One that made no path at all is static too when it answers no
  // other (`dynamicParams = false`, which Next writes as `fallback: false`): every path of it is a 404.
  const prerendered = new Set(Object.entries(prerender.routes).flatMap(([route, entry]) => [route, entry?.srcRoute]));
  const closed = (route) => prerender.dynamicRoutes?.[route]?.fallback === false;
  return pages.filter((route) => !prerendered.has(route) && !closed(route) && !allowed.includes(route));
}

/**
 * Reads both manifests from a `.next` directory.
 * @throws with the command to run when the build did not write them, or when one is not JSON
 */
export function readBuildManifests(nextDir) {
  const files = [APP_ROUTES_FILE, PRERENDER_FILE].map((name) => path.join(nextDir, name));
  const missing = files.filter((file) => !existsSync(file));
  if (missing.length) {
    throw new Error(`${missing.join(" and ")} ${missing.length === 1 ? "was" : "were"} not found: the web build writes ${missing.length === 1 ? "it" : "them"}, so run \`${BUILD_COMMAND}\` first (\`pnpm build:check\` does)`);
  }
  const [appPathRoutes, prerender] = files.map((file) => {
    try {
      return JSON.parse(readFileSync(file, "utf8"));
    } catch (error) {
      throw new Error(`${file} is not valid JSON (${error.message}): run \`${BUILD_COMMAND}\` again`);
    }
  });
  return { appPathRoutes, prerender };
}

/** The message of a failed check: each route by name, why it matters, and how to allow one on purpose. */
export function describeOnDemandPages(routes) {
  const many = routes.length > 1;
  return [
    `${many ? `${routes.length} pages were` : "a page was"} expected to be prerendered, and the build renders ${many ? "them" : "it"} on demand:`,
    ...routes.map((route) => `  - ${route}`),
    "Every page is meant to be static (the rendering baseline, ADR-0004 §6; see apps/web/src/rendering-baseline.test.ts).",
    "Look for what reads the request in the page or in what it imports (cookies(), headers(), searchParams) and for a route segment option (dynamic, revalidate).",
    "A page that should render on demand is a deliberate change: decide it first, then add its route to ALLOWED_ON_DEMAND in scripts/lib/static-pages.mjs.",
  ].join("\n");
}
