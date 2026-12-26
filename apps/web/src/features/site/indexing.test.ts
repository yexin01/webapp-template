import path from "node:path";

import type { Metadata } from "next";

import { appDir, layouts, routes } from "@/lib/app-routes.testing";
import { isPublicPage } from "@/lib/page-access";

import { indexedPage, indexedPaths, siteMetadata } from "./seo";

/**
 * SITE-07: no page that needs sign-in may be listed by a search engine, the pages added after this one included. Every
 * page and layout under src/app is loaded as it is, and each page's metadata is merged over its layouts' the way
 * Next.js merges them: key by key, the nearer file replacing a whole key.
 */
type Module = {
  metadata?: Metadata;
  generateMetadata?: (props: object, parent: Promise<object>) => Metadata | Promise<Metadata>;
};

/** A page as a search engine would see it: its route, and the metadata of its layouts and itself, outermost first. */
type Page = { pattern: string; file: string; samples: string[]; chain: Metadata[] };

async function metadataOf(file: string): Promise<Metadata> {
  // Found on disk and imported as the test runs: a list made when this file was transformed would miss a new page.
  const { metadata, generateMetadata } = (await import(/* @vite-ignore */ path.join(appDir, file))) as Module;
  return (await generateMetadata?.({ params: Promise.resolve({}) }, Promise.resolve({}))) ?? metadata ?? {};
}

async function applicationPages(): Promise<Page[]> {
  const folder = (file: string) => file.slice(0, file.lastIndexOf("/") + 1);
  const all = layouts().sort((a, b) => a.length - b.length);
  return Promise.all(
    routes()
      .filter(({ file }) => /(?:^|\/)page\./.test(file))
      .map(async ({ pattern, file, samples }) => {
        const wrappers = all.filter((layout) => folder(file).startsWith(folder(layout)));
        return { pattern, file, samples, chain: await Promise.all([...wrappers, file].map(metadataOf)) };
      }),
  );
}

/** Whether a search engine may list a page whose `robots` metadata is this: a tag that does not say no, or none. */
function mayBeIndexed(robots: Metadata["robots"]): boolean {
  if (typeof robots === "string") return !/\b(?:noindex|none)\b/i.test(robots);
  return robots?.index !== false;
}

/** What is wrong with what these pages tell a search engine, given the pages the sitemap lists. */
function indexingProblems(pages: Page[], listed: readonly string[]): string[] {
  return pages.flatMap(({ pattern, file, samples, chain }) => {
    const merged: Metadata = Object.assign({}, ...chain);
    const indexable = mayBeIndexed(merged.robots);
    if (!samples.every(isPublicPage)) {
      return indexable
        ? [`${file}: needs sign-in, but search engines may list it. Remove its \`robots\` metadata.`]
        : [];
    }
    if (!listed.includes(pattern)) {
      return indexable ? [`${file}: search engines may list it, but the sitemap does not.`] : [];
    }
    const found: string[] = [];
    if (!indexable) {
      found.push(`${file}: the sitemap lists it, but it is noindex. Spread indexedPage("${pattern}").`);
    }
    if (merged.alternates?.canonical !== pattern)
      found.push(`${file}: its canonical address is not ${pattern}.`);
    if (chain.slice(1).some((own) => "openGraph" in own || "twitter" in own)) {
      found.push(`${file}: sets openGraph or twitter itself, which drops the preview image.`);
    }
    return found;
  });
}

describe("what search engines are told about the application's pages", () => {
  // The first to run loads every page of the application, which takes several seconds on a busy machine.
  it(
    "lets them list exactly the pages of the sitemap, and no page that needs sign-in",
    { timeout: 30_000 },
    async () => {
      const pages = await applicationPages();
      expect(pages.map(({ pattern }) => pattern)).toEqual(
        expect.arrayContaining(["/", "/dashboard", "/terms"]),
      );
      expect(indexingProblems(pages, indexedPaths())).toEqual([]);
      expect(indexedPaths().filter((path) => !pages.some(({ pattern }) => pattern === path))).toEqual([]);
    },
  );

  it("marks every page noindex in the root layout, which a page that says nothing inherits", async () => {
    const root = await metadataOf("layout.tsx");
    expect(root.robots).toEqual({ index: false, follow: false });
    expect(root.metadataBase).toBe(siteMetadata.metadataBase);
  });
});

// What the check above does with a page that does not exist yet (the list of pages is read from src/app, so a new page
// is judged by these rules without anybody adding it anywhere).
describe("a page added later", () => {
  const added = (...chain: Metadata[]): Page => ({
    pattern: "/reports",
    file: "reports/page.tsx",
    samples: ["/reports"],
    chain: [siteMetadata, ...chain],
  });
  const listed = ["/"];

  it("is not indexed when it says nothing about it", () => {
    expect(indexingProblems([added({ title: "Reports" })], listed)).toEqual([]);
  });

  it.each<[string, Metadata[]]>([
    ["asks to be indexed", [{ robots: { index: true } }]],
    ["sets robots without saying index", [{ robots: { follow: true } }]],
    ["writes robots as a string", [{ robots: "index, follow" }]],
    ["sits under a layout that asks for it", [{ robots: { index: true } }, { title: "Reports" }]],
    ["opts in as a public page does", [indexedPage("/reports")]],
  ])("fails the check when it needs sign-in and %s", (_case, chain) => {
    expect(indexingProblems([added(...chain)], listed)).toEqual([
      "reports/page.tsx: needs sign-in, but search engines may list it. Remove its `robots` metadata.",
    ]);
  });

  const publicPage = (...chain: Metadata[]): Page => ({
    pattern: "/terms",
    file: "terms/page.tsx",
    samples: ["/terms"],
    chain: [siteMetadata, ...chain],
  });

  it("fails the check when it is public, listed, and forgets to opt in", () => {
    expect(indexingProblems([publicPage({ title: "Terms" })], ["/terms"])).toEqual([
      'terms/page.tsx: the sitemap lists it, but it is noindex. Spread indexedPage("/terms").',
      "terms/page.tsx: its canonical address is not /terms.",
    ]);
  });

  it("fails the check when a public page opts in and no sitemap lists it", () => {
    expect(indexingProblems([publicPage(indexedPage("/terms"))], listed)).toEqual([
      "terms/page.tsx: search engines may list it, but the sitemap does not.",
    ]);
  });

  it("fails the check when a listed page would lose the preview image", () => {
    const page = publicPage({ ...indexedPage("/terms"), openGraph: { title: "Terms" } });
    expect(indexingProblems([page], ["/terms"])).toEqual([
      "terms/page.tsx: sets openGraph or twitter itself, which drops the preview image.",
    ]);
  });
});
