import path from "node:path";

import type { Metadata } from "next";

import { appDir, layouts, routes } from "@/lib/app-routes.testing";
import { isPublicPage } from "@/lib/page-access";

/**
 * What a search engine may index, held to the file tree (SEO-03, SEO-04; docs/features/seo.md): every page of
 * src/app, its metadata merged over its layouts' as Next.js merges it (a key a child sets replaces the parent's),
 * in each environment, and the sitemap that app/sitemap.ts answers. A page behind the sign-in is never indexable, a
 * public page is indexable only in production and only when it is meant to be found, and every public page says
 * what it is: title, description, canonical address and cards. A page made from data is read at every address its
 * generateStaticParams names; a layout's metadata is read as its static export.
 */
const ORIGIN = "https://app.example.com";
const ENVIRONMENTS = ["local", "test", "preview", "production"] as const;

type Visit = { url: string; file: string; own: Metadata; effective: Metadata };
type Rules = { unlisted: (url: string) => boolean; listed: string[]; appEnv: string };
type Params = Record<string, string>;
type PageModule = {
  metadata?: Metadata;
  generateMetadata?: (props: { params: Promise<Params> }) => Metadata | Promise<Metadata>;
  generateStaticParams?: () => Params[] | Promise<Params[]>;
};

afterEach(() => vi.unstubAllEnvs());

const load = async <T>(file: string) => (await import(/* @vite-ignore */ path.join(appDir, file))) as T;

async function layoutMetadata(file: string): Promise<Metadata> {
  const source = await load<PageModule>(file);
  if (source.generateMetadata) throw new Error(`${file} computes its metadata: extend this test to read it.`);
  return source.metadata ?? {};
}

/** The addresses a page answers, each with its own metadata: one, or those a [slug] page is made at. */
async function pagesOf(pattern: string, file: string, source: PageModule) {
  const named = (await source.generateStaticParams?.()) ?? [];
  if (!named.length) {
    if (source.generateMetadata)
      throw new Error(`${file} computes its metadata and names no address in generateStaticParams.`);
    return [{ url: pattern, own: source.metadata ?? {} }];
  }
  return Promise.all(
    named.map(async (params) => ({
      url: pattern.replace(/\[(\w+)\]/g, (segment, name: string) =>
        name in params ? encodeURIComponent(String(params[name])) : segment,
      ),
      own: source.generateMetadata
        ? await source.generateMetadata({ params: Promise.resolve(params) })
        : (source.metadata ?? {}),
    })),
  );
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
  const { UNLISTED_PUBLIC_PAGES, covers } = await import("@/features/seo");
  const { default: sitemap } = await import("./sitemap");
  const pages = routes().filter((route) => /(^|[\\/])page\./.test(route.file));
  const visits: Visit[] = [];
  for (const route of pages) {
    const inherited: Metadata[] = [];
    for (const layout of layoutsOf(route.file)) inherited.push(await layoutMetadata(layout));
    for (const { url, own } of await pagesOf(route.pattern, route.file, await load<PageModule>(route.file))) {
      visits.push({ url, file: route.file, own, effective: Object.assign({}, ...inherited, own) });
    }
  }
  const rules: Rules = {
    appEnv,
    unlisted: (url) => Object.keys(UNLISTED_PUBLIC_PAGES).some((entry) => covers(entry, url)),
    listed: (await sitemap()).map((entry) => new URL(entry.url.replaceAll("&amp;", "&")).pathname),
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

  // A page made from data (docs/features/seo.md): the walk reads each address it names, as a search engine would.
  it("reads a page made from data at every address it names, with the metadata it computes for each", async () => {
    const made = await pagesOf("/blog/[slug]", "blog/[slug]/page.tsx", {
      generateStaticParams: () => [{ slug: "first" }, { slug: "why?" }],
      generateMetadata: async ({ params }) => ({ title: (await params).slug }),
    });
    expect(made).toEqual([
      { url: "/blog/first", own: { title: "first" } },
      { url: "/blog/why%3F", own: { title: "why?" } },
    ]);
    const unnamed = pagesOf("/blog/[slug]", "blog/[slug]/page.tsx", { generateMetadata: () => ({}) });
    await expect(unnamed).rejects.toThrow(/generateStaticParams/);
  });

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
