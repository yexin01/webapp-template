// @vitest-environment jsdom
import { resolveSitemap } from "next/dist/build/webpack/loaders/metadata/resolve-route-data";
import { afterEach, describe, expect, it, vi } from "vitest";

import { loadSeo } from "./site.testing";

afterEach(() => vi.unstubAllEnvs());

/** The addresses in the file a search engine gets, read by an XML parser. */
function locations(xml: string): string[] {
  const document = new DOMParser().parseFromString(xml, "application/xml");
  expect(document.getElementsByTagName("parsererror"), xml).toHaveLength(0);
  return Array.from(document.getElementsByTagName("loc"), (node) => node.textContent ?? "");
}

describe("sitemap.xml", () => {
  it.each(["local", "test", "preview", "production"])(
    "%s: lists the public pages meant to be found, at the site's address",
    async (appEnv) => {
      const { sitemapEntries, findablePages } = await loadSeo({ appEnv });
      const listed = locations(resolveSitemap(sitemapEntries()));
      expect(listed).toEqual(findablePages().map((path) => new URL(path, "https://app.example.com").href));
      expect(listed).toContain("https://app.example.com/");
      expect(listed.join(" ")).not.toContain("sign-");
    },
  );

  it("follows the list of public pages: one made public is in it, one that stops being public leaves it", async () => {
    const { sitemapEntries } = await loadSeo();
    const listed = (pages: string[]) => locations(resolveSitemap(sitemapEntries(pages)));
    expect(listed(["/", "/pricing", "/docs/*", "/sign-in/*"])).toEqual([
      "https://app.example.com/",
      "https://app.example.com/pricing",
      "https://app.example.com/docs",
    ]);
    expect(listed(["/", "/sign-in/*"])).toEqual(["https://app.example.com/"]);
  });

  it("stays well-formed XML for a path that holds a character XML reserves", async () => {
    const { sitemapEntries } = await loadSeo();
    expect(locations(resolveSitemap(sitemapEntries(["/a&b", "/q'uote", "/<x>", "/a&amp;b"])))).toEqual([
      "https://app.example.com/a&b",
      "https://app.example.com/q'uote",
      "https://app.example.com/%3Cx%3E",
      "https://app.example.com/a&amp;b",
    ]);
  });
});
