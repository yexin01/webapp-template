import path from "node:path";

import type { Metadata } from "next";

import { appDir, layouts, routes } from "@/lib/app-routes.testing";
import { isPublicPage } from "@/lib/page-access";

/**
 * What a search engine may index, held to the file tree (SEO-03, SEO-04; docs/features/seo.md): every page of
 * src/app, its metadata merged over its layouts' as Next.js merges it (a key a child sets replaces the parent's),
 * in each environment. A page behind the sign-in is never indexable, a public page is indexable only in production
 * and only when it is meant to be found, and every public page says what it is: title, description, canonical
 * address and cards. The walk reads static `metadata` exports only.
 */
const ORIGIN = "https://app.example.com";
const ENVIRONMENTS = ["local", "test", "preview", "production"] as const;

type Visit = { url: string; file: string; own: Metadata; effective: Metadata };
type Rules = { unlisted: (url: string) => boolean; listed: string[]; appEnv: string };

afterEach(() => vi.unstubAllEnvs());

async function metadataOf(file: string): Promise<Metadata> {
  const source = (await import(/* @vite-ignore */ path.join(appDir, file))) as Record<string, unknown>;
  if (source.generateMetadata) throw new Error(`${file} computes its metadata: extend this test to read it.`);
  return (source.metadata ?? {}) as Metadata;
}

/** The layouts around a page, the root first. */
const layoutsOf = (page: string) =>
  layouts()
    .filter((layout) => {
      const folder = path.dirname(layout);
      return folder === "." || page.startsWith(`${folder}${path.sep}`);
    })
    .sort((a, b) => a.length - b.length);

/** The app built for `appEnv`, as next.config.ts hands the values to it. */
async function visit(appEnv: string) {
  vi.resetModules();
  vi.stubEnv("NEXT_PUBLIC_APP_ENV", appEnv);
  vi.stubEnv("NEXT_PUBLIC_SITE_ORIGIN", ORIGIN);
  vi.stubEnv("NEXT_PUBLIC_SITE_NAME", "Example App");
  const { UNLISTED_PUBLIC_PAGES, covers, sitemapEntries } = await import("@/features/seo");
  const pages = routes().filter((route) => /(^|[\\/])page\./.test(route.file));
  const visits: Visit[] = [];
  for (const route of pages) {
    const own = await metadataOf(route.file);
    const inherited: Metadata[] = [];
    for (const layout of layoutsOf(route.file)) inherited.push(await metadataOf(layout));
    visits.push({
      url: route.pattern,
      file: route.file,
      own,
      effective: Object.assign({}, ...inherited, own),
    });
  }
  const rules: Rules = {
    appEnv,
    unlisted: (url) => Object.keys(UNLISTED_PUBLIC_PAGES).some((entry) => covers(entry, url)),
    listed: sitemapEntries().map((entry) => new URL(entry.url.replaceAll("&amp;", "&")).pathname),
  };
  return { visits, rules };
}

/** Whether a robots value lets a crawler index the page; no value lets it. */
function indexable(robots: Metadata["robots"]): boolean {
  if (typeof robots === "string") return !/noindex|none/i.test(robots);
  if (!robots) return true;
  const google = robots.googleBot;
  const overrides = typeof google === "string" ? !/noindex|none/i.test(google) : google?.index === true;
  return robots.index !== false || overrides;
}

/** What is wrong with the pages for a search engine, one line each. */
function problems(visits: Visit[], { appEnv, unlisted, listed }: Rules): string[] {
  const found: string[] = [];
  for (const { url, file, own, effective } of visits) {
    const say = (what: string) => found.push(`${url} (${file}): ${what}`);
    const open = isPublicPage(url);
    const findable = open && !unlisted(url);
    const expected = findable && appEnv === "production";
    if (indexable(effective.robots) !== expected) say(expected ? "cannot be indexed" : "can be indexed");
    if (findable && !listed.includes(url))
      say("is public, neither in the sitemap nor in UNLISTED_PUBLIC_PAGES");
    if (!open) continue;
    const canonical = new URL(url, ORIGIN).href;
    if (!own.title) say("has no title of its own");
    if (!own.description) say("has no description of its own");
    if (own.alternates?.canonical !== canonical) say(`lacks the canonical address ${canonical}`);
    const card = own.openGraph as { title?: unknown; description?: unknown; url?: unknown; images?: unknown };
    const images = (card?.images ?? []) as { url?: string }[];
    if (!card?.title || !card.description || card.url !== canonical)
      say("lacks Open Graph title, description or url");
    if (!images.length || !images.every((image) => image.url?.startsWith(`${ORIGIN}/`)))
      say("lacks a card image");
    const twitter = own.twitter as {
      card?: string;
      title?: unknown;
      description?: unknown;
      images?: unknown;
    };
    if (
      twitter?.card !== "summary_large_image" ||
      !twitter.title ||
      !twitter.description ||
      !twitter.images
    ) {
      say("lacks its Twitter card");
    }
  }
  for (const address of listed) {
    if (!visits.some((page) => page.url === address && isPublicPage(page.url))) {
      found.push(`the sitemap lists ${address}, which no public page answers`);
    }
  }
  return found;
}

describe("the pages a search engine reads", () => {
  it.each(ENVIRONMENTS)(
    "%s: every page is as indexable as it may be, and public pages say what they are",
    async (appEnv) => {
      const { visits, rules } = await visit(appEnv);
      expect(visits.map((page) => page.url)).toEqual(expect.arrayContaining(["/", "/dashboard", "/sign-in"]));
      expect(problems(visits, rules)).toEqual([]);
    },
  );

  it("finds what is wrong with a page that breaks the rules", () => {
    const rules: Rules = { appEnv: "production", unlisted: () => false, listed: ["/", "/gone"] };
    const page = (url: string, own: Metadata, effective: Metadata = own): Visit => ({
      url,
      file: `${url.slice(1)}/page.tsx`,
      own,
      effective,
    });
    const noIndex = { index: false, follow: false };
    const found = problems(
      [
        page("/dashboard", {}, { robots: noIndex }),
        page("/settings", {}),
        page("/members", {}, { robots: { index: true } }),
        page("/reports", {}, { robots: { index: false, googleBot: { index: true } } }),
        page("/", { title: "Home", alternates: { canonical: `${ORIGIN}/other` }, robots: noIndex }),
        page("/sign-up", {}, { robots: noIndex }),
      ],
      rules,
    );
    expect(found).toEqual(
      expect.arrayContaining([
        "/settings (settings/page.tsx): can be indexed",
        "/members (members/page.tsx): can be indexed",
        "/reports (reports/page.tsx): can be indexed",
        "/ (/page.tsx): cannot be indexed",
        "/ (/page.tsx): has no description of its own",
        `/ (/page.tsx): lacks the canonical address ${ORIGIN}/`,
        "/sign-up (sign-up/page.tsx): is public, neither in the sitemap nor in UNLISTED_PUBLIC_PAGES",
        "/sign-up (sign-up/page.tsx): has no title of its own",
        "the sitemap lists /gone, which no public page answers",
      ]),
    );
    expect(found.filter((line) => line.startsWith("/dashboard"))).toEqual([]);
  });
});
